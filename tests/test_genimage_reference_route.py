"""참조 그림이 있는 작업도 모델의 첫 도구 목록에서 바로 그릴 수 있어야 한다."""
import pytest

from alture_jarvis.code_runtime import CodePackMenu
from alture_jarvis.genimage_tools import GEN_IMAGE_TOOL
from alture_jarvis.pack_bridge import PackBridge
from alture_jarvis.runtime import _IMAGE_REQUEST
from test_image_request_routes_to_hands_1126 import _Model, _runtime


REFERENCE = r"C:\Users\user\Documents\Sonjari\genimage\img_20261203_102706_42017\rpg_heroine_42017_s42017.png"
FRONT = (
    '"Same character, same face, same outfit, same colors and same body proportions as the reference image. '
    'Exactly front view. Strict T-pose: both arms raised to shoulder height and stretched perfectly straight '
    'and horizontal, forming one straight line from fingertip to fingertip, elbows locked straight, palms facing '
    'down, fingers together. Legs straight. Whole body head to toe in frame, plain pure white background, clean cel shading."'
)
SIDE = (
    '"Same character, same face, same outfit, same colors and exactly the same body proportions and height as the '
    'reference image. Exact side view (profile) facing left, standing straight, arms stretched straight out '
    'horizontally at shoulder height, legs straight. Whole body head to toe in frame, plain pure white background, clean cel shading."'
)
EDIT = (
    f"그림 모델의 참조 그림 편집으로 4장을 그려 줘. 참조 그림은 이 한 장: {REFERENCE} (1024 정사각, plain, 3D 틀 쓰지 않음).\n"
    f"① 정면 고침 2장(씨앗 42017 · 5150), 영어 글은 그대로: {FRONT}\n"
    f"② 옆모습 2장(씨앗 42017 · 5150), 영어 글은 그대로: {SIDE}\n"
    "파일 이름은 heroine_front_fix_씨앗 · heroine_side_씨앗. 다 그리면 네 파일 경로를 알려 줘. 하지 말 것: 글 바꾸기 · 3D 만들기."
)
REFS = (
    f"그림 모델로 우리 RPG 여주인공을 4장 더 그려 줘(1024 정사각, plain, 3D 틀 쓰지 않음). 참조 그림(refs)으로 이 그림 한 장을 넣는다: {REFERENCE}\n"
    f"① 정면 2장(씨앗 42017 · 5150), 그림에 넣을 영어 글은 그대로: {FRONT}\n"
    f"② 옆모습 2장(씨앗 42017 · 5150), 영어 글은 그대로: {SIDE}\n"
    "다 그리면 네 파일 경로를 알려 줘. 하지 말 것: 글 바꾸기 · 3D 만들기."
)
DRAW = (
    "그림 모델로 우리만의 RPG 여주인공 캐릭터 설정화를 씨앗을 바꿔 3장 그려 줘(1024 정사각, 씨앗 1203 · 7731 · 42017). "
    '그림에 넣을 영어 글은 아래 그대로 쓴다: "Full-body character design reference of an original adult woman for a premium '
    'fantasy RPG, anime art style, elegant and very tall with long legs, 9.5 heads tall proportions. Standing in a strict '
    'T-pose: arms stretched straight out horizontally to the sides, palms facing down, fingers together, legs straight '
    'and slightly apart. Exactly front view, facing the camera, symmetrical. Long flowing silver-lavender hair in clear '
    'separate locks, side-swept bangs. Elegant knight-mage outfit: fitted deep violet and silver light armor bodice '
    'with a high collar, long sleeves, a long split skirt over fitted leggings, knee-high armored boots, simple clean '
    'shapes, no fine surface patterns, no text. Whole body from head to toe in frame and centered, plain pure white '
    'background, soft even lighting, clean cel shading, sharp focus." 3D 용 장난감 틀(for_3d)은 쓰지 않는다. '
    "다 그리면 세 파일 경로를 알려 줘. 하지 말 것: 글 바꾸기 · 3D 만들기."
)


@pytest.mark.parametrize(("task", "window", "role"), [
    pytest.param(EDIT, 131072, "chat", id="edit"),
    pytest.param(REFS, 131072, "chat", id="refs"),
    pytest.param(DRAW, 131072, "chat", id="no-path"),
    pytest.param(REFS, 32768, "chat", id="compact"),
    pytest.param(EDIT, 32768, "code", id="code-profile"),
])
def test_genimage_offered_to_model(tmp_path, monkeypatch, task, window, role):
    runtime = _runtime(tmp_path)
    runtime.ollama = _Model()
    monkeypatch.setattr(runtime.genimage_tools, "enabled", lambda: True)
    agent = runtime.agent
    monkeypatch.setattr(agent, "_job_window", lambda *args: window)
    # 설치된 다른 도구 수와 무관하게 운영 감사 로그의 '목록 좁힘' 조건을 재현한다.
    monkeypatch.setattr("alture_jarvis.tool_roster._ROUTE_WHOLE_LIST_MAX_SHARE", 0)
    route, _, _ = runtime._general_route(task, "session", job_id="draw")
    assert route == "agent"

    class ModelCalled(Exception):
        pass

    def capture(*args, tools, allowed_code_tools, **kwargs):
        offered = [s["function"] for s in tools if s["function"]["name"] == "gen_image"]
        assert len(offered) == 1
        assert "refs" in offered[0]["parameters"]["properties"]
        assert allowed_code_tools is None or "gen_image" in allowed_code_tools
        raise ModelCalled

    monkeypatch.setattr(agent, "_model_turn_that_may_step_aside", capture)
    local = runtime._requires_local_inspection(task)
    assert local == (task != DRAW)
    with pytest.raises(ModelCalled):
        agent.run(task, job_id="draw", model_role=role, must_observe=local,
                  observe_reasons=frozenset({"local"} if local else ()))


@pytest.mark.parametrize("args", [{}, {"pack": "genimage"}, {"pack": "genimage", "tool": "gen_image"}])
def test_pack_lookup_points_to_direct_image_call(args):
    bridge = PackBridge({}, [GEN_IMAGE_TOOL])
    target, _, result = bridge.resolve(args, set())
    assert not target
    assert "gen_image" in result["instruction"]
    assert "error" not in result
    assert "genimage" not in result.get("packs", [])


def test_legacy_pack_lookup_also_identifies_builtin():
    menu = CodePackMenu([], {"gen_image"}, EDIT, "")
    result = menu.lookup("genimage", set())
    assert result["builtin_tool"] == "gen_image" and "error" not in result


def test_no_redirect_to_inactive_image_tool():
    bridge = PackBridge({}, [])
    assert bridge.resolve({"pack": "genimage"}, set())[2] == {"error": "code_pack_unavailable"}


@pytest.mark.parametrize("task", ["이 사진을 편집해 줘", "edit the attached image"])
def test_image_edit_without_draw_verb(task):
    assert _IMAGE_REQUEST.search(task)


def test_asking_about_an_image_editor_is_not_an_edit():
    assert not _IMAGE_REQUEST.search("이미지 편집 프로그램의 단축키를 알려 줘")
