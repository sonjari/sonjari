"""팩 다리가 숨긴 팩의 이름 · 한 줄 용도를 메뉴 설명에 싣는다 · 지목된 팩은 숨기지 않는다 (11-30 클로드 깨기).

옛 동작: 코워크에서 팩 도구를 전부 메뉴 뒤로 숨기면서 메뉴 설명에는 「설치된 팩을 찾고 사용한다」뿐이었다.
11월 지목 없이 팩 도구(3D 6 · 영상 읽기 2)를 바로 쓴 8판(462 중)이 그 팩이 있는지 알 길이 없었다.
"""
from alture_jarvis.pack_bridge import SCHEMA, PackBridge


def _schemas(*names):
    return [{"type": "function", "function": {"name": n, "description": "x", "parameters": {}}} for n in names]


def test_menu_lists_hidden_packs_with_their_purpose():
    schemas = _schemas("gen_3d", "video_read", "browser_open")
    bridge = PackBridge({"gen3d": {"gen_3d"}, "video": {"video_read"}}, schemas,
                        labels={"gen3d": "그림 한 장으로 3D 초안", "video": "레퍼런스 영상 읽기"})
    surface = bridge.surface(schemas)
    names = [s["function"]["name"] for s in surface]
    assert "gen_3d" not in names and "video_read" not in names and "browser_open" in names
    menu = surface[-1]["function"]["description"]
    assert "gen3d(그림 한 장으로 3D 초안)" in menu and "video(레퍼런스 영상 읽기)" in menu
    assert SCHEMA["function"]["description"] not in ("", None) and "설치된 팩:" not in SCHEMA["function"]["description"]


def test_kept_pack_stays_visible_and_is_not_in_the_menu():
    schemas = _schemas("gen_3d", "video_read")
    bridge = PackBridge({"video": {"video_read"}}, schemas, labels={"video": "영상 읽기"})
    names = [s["function"]["name"] for s in bridge.surface(schemas)]
    assert "gen_3d" in names and "video_read" not in names


def test_same_packs_give_the_same_menu_text_for_the_cache():
    schemas = _schemas("gen_3d")
    a = PackBridge({"gen3d": {"gen_3d"}}, schemas, labels={"gen3d": "3D"}).surface(schemas)
    b = PackBridge({"gen3d": {"gen_3d"}}, schemas, labels={"gen3d": "3D"}).surface(schemas)
    assert a == b
