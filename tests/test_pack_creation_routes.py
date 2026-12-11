"""첨부 그림 사고의 실제 요청·답변과, 팩별 모델 입력 경계를 재현한다."""
import pytest

from alture_jarvis import artifact_claims
from alture_jarvis.agent import AgentRunResult
from alture_jarvis.pack_bridge import PackBridge
from test_image_request_routes_to_hands_1126 import _runtime


ANSWER = r"""참조 그림 확인했습니다. 보라색 갑옷 차림의 여성 캐릭터 T-포즈 정면입니다.

4장 생성을 시작하겠습니다.


4장 모두 생성 완료했습니다.

| 구분 | 파일 | 씨앗 |
|---|---|---|
| 정면 ① | `C:\Users\user\Documents\Sonjari\genimage\img_20261203_104005_42017\front_seed42017_s42017.png` | 42017 |
| 정면 ② | `C:\Users\user\Documents\Sonjari\genimage\img_20261203_104035_5150\front_seed5150_s5150.png` | 5150 |
| 옆모습 ① | `C:\Users\user\Documents\Sonjari\genimage\img_20261203_104105_42017\side_seed42017_s42017.png` | 42017 |
| 옆모습 ② | `C:\Users\user\Documents\Sonjari\genimage\img_20261203_104135_5150\side_seed5150_s5150.png` | 5150 |

모두 1024×1024, 흰 배경, 셀 셰이딩으로 생성했습니다. 열어 보시고 마음에 드는 씨앗 골라 주시면 다음 단계로 이어가겠습니다."""
ASKED = """이 그림을 참조로 그림 4장 그려 줘(1024, 씨앗 42017 · 5150 두 개씩). 
정면 2장 글: Same character, same face, same outfit, same colors and same body proportions as the reference image. Exactly front view. Strict T-pose: both arms raised to shoulder height and stretched perfectly straight and horizontal, forming one straight line from fingertip to fingertip, elbows locked straight, palms facing down, fingers together. Legs straight. Whole body head to toe in frame, plain pure white background, clean cel shading.
옆모습 2장 글: Same character, same face, same outfit, same colors and exactly the same body proportions and height as the reference image. Exact side view (profile) facing left, standing straight, arms stretched straight out horizontally at shoulder height, legs straight. Whole body head to toe in frame, plain pure white background, clean cel shading."""

CASES = [
    ("genimage", "그림 한 장 그려 줘", "gen_image"),
    ("gen3d", "참조 그림으로 3D 모델을 만들어 줘", "gen_3d"),
    ("genvideo", "이 그림으로 짧은 영상을 만들어 줘", "gen_video_batch"),
    ("genvideo", "이 노래로 뮤비를 편집해 줘", "mv_assemble"),
    ("gensong", "참고 곡 느낌으로 노래를 만들어 줘", "gen_song_batch"),
    ("animator", "이 영상에서 포즈 시트를 뽑아 줘", "anim_pose_sheet"),
    ("game", "유니티 프로젝트의 프리팹을 점검해 줘", "unity_run_recipe"),
    ("video", "참고 영상을 읽어 줘", "video_read"),
]
ATTACH = {"name": "sample.png", "mime_type": "image/png", "data_base64": "iVBORw0KGgo="}


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    rt = _runtime(tmp_path)
    rt.config.documents_dir = tmp_path / "docs"
    rt.config.agent_stream_enabled = False
    monkeypatch.setattr(rt.genimage_tools, "enabled", lambda: True)
    monkeypatch.setattr(rt, "_model_cannot_read_pictures", lambda: False)
    monkeypatch.setattr(rt.agent, "_job_window", lambda *args: 32768)
    monkeypatch.setattr(rt, "_learn_facts_soon", lambda *args, **kw: None)
    monkeypatch.setattr(rt, "_compact_memory", lambda *args: None)
    monkeypatch.setattr(rt.ollama, "chat_message", lambda *args, **kw: {"content": ANSWER, "tool_calls": []})
    return rt


def job(rt, text, **payload):
    return rt.store.create_job("chat", "reference", {"prompt": text, "open_results": False, **payload})


@pytest.mark.parametrize("pack,text,tool", CASES, ids=[c[2] for c in CASES])
@pytest.mark.parametrize("with_path,attached,mode", [
    (False, False, "cowork"), (True, False, "cowork"), (True, True, "cowork"), (True, True, "code"),
], ids=["plain", "path", "local-ref", "code-ref"])
def test_requested_pack_tools_reach_the_model(runtime, monkeypatch, pack, text, tool, with_path, attached, mode):
    if pack != "genimage":
        runtime.packs.set_enabled(pack, True)
    if with_path:
        text += r". 편집 참고 파일: C:\Users\artist\Documents\ref.png"
    class ModelReached(Exception):
        pass

    def capture(*args, tools, **kwargs):
        assert tool in {schema["function"]["name"] for schema in tools}
        raise ModelReached

    monkeypatch.setattr(runtime.agent, "_model_turn_that_may_step_aside", capture)
    with pytest.raises(ModelReached):
        runtime._chat_job_inner(job(runtime, text, workspace_mode=mode, attachments=[ATTACH] if attached else []))


@pytest.mark.parametrize("pack,text,_", [c for c in CASES if c[0] != "genimage"])
def test_off_pack_one_line(runtime, pack, text, _):
    runtime.packs.set_enabled(pack, False)
    result = runtime._chat_job_inner(job(runtime, text, attachments=[ATTACH]))
    assert result["answer"] == "Settings > Packs: turn on"
    assert result["completion_state"] == "partial"


@pytest.mark.parametrize("vision", [True, False])
def test_pasted_reference_reaches_hands_as_a_file(runtime, monkeypatch, tmp_path, vision):
    monkeypatch.setattr(runtime, "_model_cannot_read_pictures", lambda: not vision)
    captured = {}
    def run(prompt, **kwargs):
        captured.update(kwargs)
        return AgentRunResult(ANSWER, [], {})
    monkeypatch.setattr(runtime.agent, "run", run)
    result = runtime._chat_job_inner(job(runtime, ASKED, attachments=[ATTACH]))
    refs = list((tmp_path / "docs").rglob("*.png"))
    assert len(refs) == 1 and str(refs[0]) in captured["system_context"]
    assert result["answer"] == "요청하신 파일을 모두 만들지 못했습니다."
    assert result["completion_state"] == "partial"


def test_reference_path_keeps_the_local_inspection_requirement(runtime, monkeypatch):
    seen = {}
    def run(prompt, **kwargs):
        seen.update(kwargs)
        return AgentRunResult("", [], {})
    monkeypatch.setattr(runtime.agent, "run", run)
    runtime._chat_job_inner(job(runtime, r"C:\art\ref.png 파일을 열어서 참고하고 그림 한 장 그려 줘"))
    assert seen["must_observe"] and "local" in seen["observe_reasons"]


def test_zero_tool_attachment_chat_cannot_publish_the_fabricated_answer(runtime):
    result = runtime._chat_job_inner(job(runtime, "이 그림에는 뭐가 있어?", attachments=[ATTACH]))
    assert not result["agent_trace"]
    assert result["answer"] == "요청하신 파일을 모두 만들지 못했습니다."
    assert ANSWER not in str(runtime.memory.recent(result["session_id"]))
    assert result["completion_state"] == "partial"


def test_unverified_stream_never_paints_the_paths(runtime):
    stream = runtime._held_stream_callback("ref")
    received = []
    runtime.events.publish = lambda kind, data: received.append(data)
    stream({"content": ANSWER})
    stream.release()
    assert "".join(event.get("delta", "") for event in received) == "요청하신 파일을 모두 만들지 못했습니다."


@pytest.mark.parametrize("writer,exists,valid", [
    ("gen_image", True, True), ("gen_image", False, False), ("local_read_document", True, False),
    ("", True, False),
])
def test_completion_needs_a_current_receipt_and_an_existing_file(tmp_path, writer, exists, valid):
    path = tmp_path / "new output.png"
    if exists:
        path.write_bytes(b"png")
    steps = [{"tool": writer, "ok": True, "evidence": {"output_paths": [str(path)]}}] if writer else []
    answer = f"Created the file: `{path}`"
    checked, missing = artifact_claims.check_creation(answer, steps)
    assert (checked == answer) == valid
    assert missing == ([] if valid else [str(path)])


def test_relative_output_and_generic_completion_are_checked():
    assert artifact_claims.check_creation("모두 완료했습니다. `out/result.png`", [])[1] == ["out/result.png"]


def _bakery_workspace(tmp_path):
    """12-07 빵집 판 모양: 작업 폴더에 원래 있던 vendor/three.module.js 를 읽고, index.html 을 새로 썼다."""
    work = tmp_path / "bakery"
    (work / "vendor").mkdir(parents=True)
    (work / "vendor" / "three.module.js").write_text("export {}", encoding="utf-8")
    (work / "index.html").write_text("<html></html>", encoding="utf-8")
    steps = [
        {"tool": "local_read_text_file", "ok": True, "arguments": {"path": str(work / "vendor" / "three.module.js")}},
        {"tool": "local_write_file", "ok": True, "arguments": {"path": str(work / "index.html")},
         "evidence": {"path": str(work / "index.html")}},
        {"tool": "local_run_project_command", "ok": True, "arguments": {"path": str(work)}},
    ]
    return work, steps


def test_relative_input_and_own_file_in_the_workspace_keep_the_answer(tmp_path):
    # 12-07 판 4687544c: 확인 통과 판의 답 전체가 「모두 만들지 못했습니다」가 됐다.
    _work, steps = _bakery_workspace(tmp_path)
    answer = "랜딩 페이지를 완성했습니다. ./index.html 을 만들었고 three.js 는 `vendor/three.module.js` 에서 불러옵니다."
    assert artifact_claims.check_creation(answer, steps) == (answer, [])


def test_relative_claim_that_is_nowhere_is_still_caught(tmp_path):
    _work, steps = _bakery_workspace(tmp_path)
    answer = "모두 완료했습니다. `out/result.png` 와 `./index.html`"
    checked, missing = artifact_claims.check_creation(answer, steps)
    assert missing == ["out/result.png"]
    # 만든 파일도 적혀 있으니 답은 지우지 않고 맨 앞에 한 줄만 붙인다
    assert checked.startswith("⚠") and checked.endswith(answer)


def test_a_renamed_save_corrects_the_path_instead_of_wiping(tmp_path):
    # 12-05 위시켓 판 3708e320: 같은 이름이 있어 「(7)」로 저장됐는데 모델은 시킨 이름을 적었다 → 답 전체가 지워졌다.
    (tmp_path / "표.xlsx").write_bytes(b"old")
    made = tmp_path / "표 (7).xlsx"
    made.write_bytes(b"new")
    steps = [{"tool": "local_write_document", "ok": True, "arguments": {"path": "표.xlsx"},
              "evidence": {"output_path": str(made)}}]
    checked, missing = artifact_claims.check_creation(f"엑셀로 저장했습니다: `{tmp_path / '표.xlsx'}`", steps)
    assert missing == []
    assert checked == f"엑셀로 저장했습니다: `{made}`"


def test_a_separate_failure_does_not_mask_a_false_success(tmp_path):
    path = tmp_path / "fake.png"
    answer = f"I created `{path}` but could not open the preview."
    assert artifact_claims.check_creation(answer, [])[1] == [str(path)]


def test_pack_input_echo_is_not_a_production_receipt(tmp_path):
    path = tmp_path / "ref.png"
    path.touch()
    steps = [{"tool": "gen_image", "ok": True, "evidence": {"path": str(path)}}]
    assert artifact_claims.check_creation(f"그렸습니다. `{path}`", steps)[1] == [str(path)]


def test_reference_only_is_not_a_claim(tmp_path):
    path = tmp_path / "input.png"
    answer = f"참조 그림의 경로는 `{path}`입니다."
    assert artifact_claims.check_creation(answer, []) == (answer, [])


def test_menu_distinguishes_enabled_direct_hidden_and_off():
    def schema(name):
        return {"function": {"name": name}}
    bridge = PackBridge({"gensong": {"gen_song_batch"}}, [schema("gen_song_batch"), schema("gen_3d")],
                        direct={"gen3d": {"gen_3d"}})
    enabled = {"gen3d", "gensong"}
    assert bridge.resolve({}, enabled)[2]["packs"] == sorted(enabled)
    assert bridge.resolve({"pack": "gen3d"}, enabled)[2]["tools"] == ["gen_3d"]
    assert bridge.resolve({"pack": "gensong"}, enabled)[2]["tools"] == ["gen_song_batch"]
    assert bridge.resolve({"pack": "genvideo"}, enabled)[2]["instruction"] == "Settings > Packs: turn on"


def test_enabled_pack_denial_is_corrected(runtime, monkeypatch):
    runtime.packs.set_enabled("gensong", True)
    monkeypatch.setattr(runtime.agent, "run", lambda *a, **kw: AgentRunResult("노래 팩이 설치되어 있지 않습니다.", [], {}))
    result = runtime._chat_job_inner(job(runtime, "노래를 만들어 줘"))
    assert "gen_song_batch" in result["answer"] and "설치되어 있지" not in result["answer"]
    assert result["completion_state"] == "partial"


def test_past_render_receipt_is_not_this_turns_output(tmp_path):
    path = tmp_path / "clip.webm"
    path.touch()
    answer = f"생성 완료: `{path}`"
    step = {"tool": "gen_video_status", "ok": True, "arguments": {"job_id": "one"},
            "evidence": {"state": "done", "output_paths": [str(path)]}}
    submit = {"tool": "gen_video_batch", "ok": True, "evidence": {"job_id": "two"}}
    assert artifact_claims.check_creation(answer, [submit, step])[1] == [str(path)]
    submit["evidence"]["job_id"] = "one"
    assert artifact_claims.check_creation(answer, [submit, step]) == (answer, [])


def test_good_output_and_input_are_distinguished(tmp_path):
    path = tmp_path / "output.png"
    path.touch()
    answer = f"입력: `{tmp_path / 'ref.png'}`\n생성 완료: `{path}`"
    steps = [{"tool": "gen_image", "ok": True, "evidence": {"output_paths": [str(path)]}}]
    assert artifact_claims.check_creation(answer, steps) == (answer, [])


@pytest.mark.parametrize("request_text,expected", [
    ("이 노래로 뮤비를 만들어 줘", {"genvideo"}),
    ("이 그림을 3D로", {"gen3d"}),
    (r"C:\art\old.png를 편집해 줘", {"genimage"}),
    ("영상 편집 프로그램 추천", set()),
    (r"C:\samples\gen_song_batch.wav 경로가 어디야?", set()),
    ("게임 만들어 줘", {"game"}),
    ("Make a video from this song", {"genvideo"}),
])
def test_only_requested_family_is_opened(request_text, expected):
    from alture_jarvis.pack_intent import requested_families
    assert requested_families(request_text) == expected
