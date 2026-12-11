"""칸 하나 엔진 맞대기 스위치(12-08 · `JARVIS_ENGINE_ONE_SLOT`)."""
from alture_jarvis import engine_runtime as er


def test_switch_off_keeps_three_shared_slots(monkeypatch):
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "0")
    first = er.profiles_for(24576)[0]
    assert first.slots == 3 and first.unified
    assert "--kv-unified" in er.engine_argv("engine", "model", first, "slots")


def test_default_is_a_single_slot_100k_f16(monkeypatch):
    """12-08 대표 결정 — 기본이 칸 1 · 100K · f16 이다(스위치를 안 줘도)."""
    monkeypatch.delenv("JARVIS_ENGINE_ONE_SLOT", raising=False)
    first = er.profiles_for(24576)[0]
    assert first.slots == 1 and not first.unified and first.window == 100000
    argv = er.engine_argv("engine", "model", first, "slots")
    assert "--kv-unified" not in argv
    assert argv[argv.index("-np") + 1] == "1" and argv[argv.index("-c") + 1] == "100000"
    assert argv[argv.index("-ctk") + 1] == "f16" and argv[argv.index("-ctv") + 1] == "f16"
    # 12-08 밤 MTP 깊이 2 → 12-10 대표 「MTP3로 가고」 깊이 3 (b13071 맞대기 코드 +16% · 도구 +9% · 생각 끈 글 −8%)
    assert argv[argv.index("--spec-type") + 1] == "draft-mtp" and argv[argv.index("--spec-draft-n-max") + 1] == "3"


def test_mtp_only_on_the_24gb_profile():
    for profile in (er.MEDIUM, er.MEDIUM_LOW_VRAM, er.SMALL, er.SMALL_LOW_VRAM):
        assert "--spec-type" not in er.engine_argv("engine", "model", profile, "slots")


def test_one_slot_switch_does_not_touch_smaller_cards(monkeypatch):
    before = er.profiles_for(16000)
    monkeypatch.setenv("JARVIS_ENGINE_ONE_SLOT", "1")
    assert er.profiles_for(16000) == before
