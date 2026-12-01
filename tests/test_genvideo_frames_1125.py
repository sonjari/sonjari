"""뮤비 장면 첫 그림 — 뒷모습 막기 · 출연진 설명 · 넓은 장면 연출 · 씨앗 고르기 (2026-11-25 · 설계 §7-3).

뒷모습 규칙은 11-25 실제 장면 글 141개(원본 · 고친 판 · 베이스 바꾼 판)로 맞췄다: 막힌 것은 실제로 꺾였던 옛 P8 · 옛 F7 둘뿐 ·
혼자 사진 뒷모습(I3 · S5)은 통과 · 「behind him」(뒤로 도시 불빛) · 「behind the band」(밴드 뒤 조명) 같은 배경 말은 안 건다.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from alture_jarvis.genimage import commands as img_commands
from alture_jarvis.genvideo import frames as fr
from alture_jarvis.genvideo_tools import GenVideoTools

CAST: dict[str, dict[str, Any]] = {
    "hero": {"image": "hero.png", "role": "singer-guitarist", "desc": "black messy hair, black shirt over white t-shirt"},
    "bass": {"image": "bass.png", "role": "bassist", "desc": "light brown wavy curly hair, light grey hoodie"},
    "all4": {"image": "all4.png", "kind": "group", "count": 4},
}
GROUP = ["group", "person"]
SOLO = ["person"]

# 11-25 실제로 꺾였던 글(옛 P8 · 옛 F7)
OLD_P8 = "View from the back of the stage toward bright lights, exactly four band members on stage and nobody else"
OLD_F7 = "Seen from behind the band facing a huge crowd and a wall of lights, exactly four band members on stage"


@pytest.mark.parametrize("prompt, kinds, blocked", [
    (OLD_P8, GROUP, True),
    (OLD_F7, GROUP, True),
    ("the same young Korean man standing by a dark bedroom window at night seen from behind", SOLO, False),  # I3 — 괜찮았다
    (OLD_F7, SOLO, False),  # 혼자 사진이면 막지 않는다
    ("leaning against a dark window frame at night, the city lights behind him", GROUP, False),  # S1 · 배경
    ("Low angle wide shot, bright lights flaring behind the band, all four facing the camera", GROUP, False),  # 새 P8
    ("the band lit from behind by a strong backlight, backstage, dark background", GROUP, False),
    ("he turns his back to the camera", GROUP, True),
    ("back of his head in the foreground", GROUP, True),
])
def test_back_view_with_a_group_reference_is_blocked_only_when_the_camera_is_behind(prompt: str, kinds: list, blocked: bool) -> None:
    assert (fr.back_view_conflict(prompt, kinds) is not None) is blocked


def test_known_ambiguity_back_of_the_hall_is_blocked_with_a_reason() -> None:
    """알려진 한계: 「공연장 맨 뒤에서 본 밴드」는 사실 앞모습인데 걸린다 — 까닭을 돌려주니 글을 바꾸면 된다(from the very back)."""
    why = fr.back_view_conflict("the band seen from the back of the hall", GROUP)
    assert why and "앞 · 옆 구도" in why
    assert fr.back_view_conflict("Extreme wide shot from the very back of a packed concert hall", GROUP) is None


def test_names_become_cast_descriptions_and_unused_people_are_added() -> None:
    text = fr.expand_prompt("{hero} sings at the front", CAST, ["hero", "bass", "all4"])
    assert "the singer-guitarist from the reference photo (black messy hair" in text
    assert "Also in the picture: the bassist from the reference photo (light brown wavy curly hair" in text
    assert "group reference" not in text  # 단체 사진은 사람 설명으로 안 붙인다
    with pytest.raises(fr.FramesError, match="출연진에 없는 이름"):
        fr.expand_prompt("{drummer} plays", CAST, [])


def test_wide_staging_is_added_after_the_back_view_check_so_it_never_blocks_itself() -> None:
    assert "seen from behind" in fr.WIDE_STAGING  # 관객 실루엣 문구 — 이 말 때문에 넓은 장면이 스스로 막히면 안 된다
    spec = fr.validate_spec(CAST, [{"shot": "P9", "refs": ["all4", "hero"], "prompt": "Wide shot, {hero} sings", "people": 4,
                                    "wide": True}])
    assert spec["errors"] == [] and "out of focus" in spec["jobs"][0]["prompt"]


def test_spec_errors_name_the_shot() -> None:
    shots = [{"shot": "P8", "refs": ["all4", "hero"], "prompt": OLD_P8},
             {"shot": "P8", "refs": ["hero"], "prompt": "x"},
             {"shot": "Z", "refs": ["drum"], "prompt": "x"},
             {"shot": "Y", "refs": ["hero"], "prompt": "x", "seeds": list(range(6))}]
    errors = " · ".join(fr.validate_spec(CAST, shots)["errors"])
    assert "P8: 「View from the back」" in errors and "같은 장면 두 번: P8" in errors and "Z: 출연진에 없는 참조" in errors
    many = [{"shot": f"S{i}", "refs": ["hero"], "prompt": "x"} for i in range(13)]  # 13 × 3 = 39장
    assert any("36장까지" in e for e in fr.validate_spec(CAST, many)["errors"])
    assert fr.validate_spec(CAST, [{"shot": "A", "prompt": "x"}], aspect="4:3")["errors"]


def test_choose_takes_the_first_seed_with_the_right_head_count() -> None:
    results = [{"ok": True, "seed": 7, "faces": 5, "image": "a"}, {"ok": False, "seed": 42}, {"ok": True, "seed": 21, "faces": 4, "image": "c"}]
    assert fr.choose(results, 4)["image"] == "c"
    assert fr.choose(results, 3) is None
    assert fr.choose(results, None)["image"] == "a"
    assert fr.choose([{"ok": False}], None) is None


def test_count_faces_without_a_detector_is_unknown_not_zero(tmp_path: Path) -> None:
    assert fr.count_faces(tmp_path / "x.png", None) is None
    assert fr.count_faces(tmp_path / "x.png", tmp_path / "missing.onnx") is None


def test_wide_frames_command_uses_both_sides_and_squares_still_work(tmp_path: Path) -> None:
    files = {"klein": tmp_path / "k.gguf", "klein_text": tmp_path / "q.gguf", "klein_vae": tmp_path / "v.safetensors"}
    cmd = img_commands.build(tmp_path / "sd-cli", files, prompt="P", out=tmp_path / "o.png", seed=7, dims=(1664, 960))
    assert cmd[cmd.index("-W") + 1] == "1664" and cmd[cmd.index("-H") + 1] == "960"
    square = img_commands.build(tmp_path / "sd-cli", files, prompt="P", out=tmp_path / "o.png", size=768, seed=7)
    assert square[square.index("-W") + 1] == "768" == square[square.index("-H") + 1]
    with pytest.raises(ValueError, match="dims"):
        img_commands.build(tmp_path / "sd-cli", files, prompt="P", out=tmp_path / "o.png", dims=(1600, 900))


# ── 뒤에서 그리는 판(가짜 그림 · 가짜 얼굴 수) ─────────────────────────
def _jobs(tmp_path: Path, faces_by_seed: dict[int, int | None], detector: bool = True, fail: set[int] | None = None) -> fr.FramesJobs:
    calls: list[int] = []

    def generate(prompt: str, *, refs: list[Path], seed: int, dims: tuple[int, int], name: str) -> dict[str, Any]:
        calls.append(seed)
        if fail and seed in fail:
            raise RuntimeError("sd_cli_failed")
        out = tmp_path / f"{name}_{seed}.png"
        out.write_text(str(seed))
        return {"ok": True, "image": str(out), "gen_sec": 1.0}

    jobs = fr.FramesJobs(tmp_path / "out", generate, lambda: (tmp_path / "det.onnx") if detector else None)
    jobs.calls = calls  # type: ignore[attr-defined]
    jobs._faces = faces_by_seed  # type: ignore[attr-defined]
    return jobs


def _wait(jobs: fr.FramesJobs, job_id: str) -> dict[str, Any]:
    for _ in range(200):
        found = jobs.get(job_id)
        if found and found["state"] == "done":
            return found
        time.sleep(0.02)
    raise AssertionError("판이 안 끝났다")


def _work(people: int | None, seeds: tuple[int, ...] = (7, 42, 21)) -> list[dict[str, Any]]:
    return [{"shot": "P8", "prompt": "x", "refs": ["hero"], "people": people, "seeds": list(seeds)}]


def test_it_stops_at_the_first_seed_with_the_right_head_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs = _jobs(tmp_path, {7: 5, 42: 4, 21: 4})
    monkeypatch.setattr(fr, "count_faces", lambda path, det: jobs._faces[int(Path(path).read_text())])  # type: ignore[attr-defined]
    done = _wait(jobs, jobs.submit(_work(4), CAST, "16:9"))
    shot = done["shots"][0]
    assert jobs.calls == [7, 42] and shot["state"] == "done" and shot["chosen"].endswith("P8_42.png")  # type: ignore[attr-defined]
    assert (tmp_path / "out" / done["job_id"] / "job.json").is_file()


def test_no_right_count_asks_a_person_and_a_failed_seed_does_not_stop_the_shot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs = _jobs(tmp_path, {7: 5, 42: 6, 21: 3}, fail={42})
    monkeypatch.setattr(fr, "count_faces", lambda path, det: jobs._faces[int(Path(path).read_text())])  # type: ignore[attr-defined]
    shot = _wait(jobs, jobs.submit(_work(4), CAST, "16:9"))["shots"][0]
    assert shot["state"] == "needs_person" and shot["chosen"] is None and "얼굴 수가 4" in shot["why"]
    assert [r["ok"] for r in shot["results"]] == [True, False, True]


def test_without_a_face_detector_the_first_picture_is_kept_but_marked_unchecked(tmp_path: Path) -> None:
    jobs = _jobs(tmp_path, {}, detector=False)
    shot = _wait(jobs, jobs.submit(_work(4), CAST, "16:9"))["shots"][0]
    assert shot["state"] == "unchecked" and shot["chosen"].endswith("P8_7.png") and "못 셌다" in shot["why"]


def test_the_job_survives_a_restart_from_its_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jobs = _jobs(tmp_path, {7: 4})
    monkeypatch.setattr(fr, "count_faces", lambda path, det: 4)
    job_id = jobs.submit(_work(4), CAST, "16:9")
    _wait(jobs, job_id)
    again = fr.FramesJobs(tmp_path / "out", lambda *a, **k: {}, lambda: None)
    assert again.get(job_id)["shots"][0]["state"] == "done"
    assert again.get("../x") is None


# ── 도구 ────────────────────────────────────────────────────────────
class _Config:
    def __init__(self, root: Path) -> None:
        self.data_dir = root / "data"
        self.documents_dir = root / "docs"
        self.output_dir = root / "outputs"
        self.genvideo_bin_dir = self.genvideo_models_dir = self.genvideo_ltx_dir = ""
        self.genvideo_gpu = self.genvideo_busy_cmd = ""


class _Packs:
    def __init__(self, on: bool = True) -> None:
        self.on = on

    def is_enabled(self, pack_id: str) -> bool:
        return self.on and pack_id == "genvideo"


def test_the_tool_refuses_a_back_view_group_shot_before_drawing(tmp_path: Path) -> None:
    for name in ("hero.png", "all4.png"):
        (tmp_path / name).write_bytes(b"x")
    tools = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    cast = {"hero": {"image": str(tmp_path / "hero.png"), "role": "singer"}, "all4": {"image": str(tmp_path / "all4.png"), "kind": "group"}}
    out = tools.mv_frames({"cast": cast, "shots": [{"shot": "F7", "refs": ["all4", "hero"], "prompt": OLD_F7, "people": 4}]})
    assert out["ok"] is False and "F7" in out["error"] and tools._frames is None  # 판을 만들지도 않았다
    off = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs(False))
    with pytest.raises(PermissionError, match="pack_disabled"):
        off.mv_frames({"cast": cast, "shots": []})


# ── 출연진(mv_cast) ─────────────────────────────────────────────────
MEMBERS = [{"name": "hero", "role": "singer-guitarist", "desc": "a young Korean man, black messy hair, black open shirt"},
           {"name": "bass", "role": "bassist", "desc": "a young Korean man, light brown wavy curly hair, light grey hoodie"}]


def test_cast_shots_need_a_real_description_and_keep_one_face() -> None:
    found = fr.cast_shots(MEMBERS)
    assert found["errors"] == [] and [j["people"] for j in found["jobs"]] == [1, 1]
    assert "does not resemble any real celebrity" in found["jobs"][0]["prompt"]
    assert "light brown wavy curly hair" in found["jobs"][1]["prompt"]
    bad = fr.cast_shots([{"name": "x y", "desc": "a young Korean man, long hair"}, {"name": "b", "desc": "man"},
                         *[{"name": f"m{i}", "desc": "a young Korean man, short hair"} for i in range(6)]])
    errors = " · ".join(bad["errors"])
    assert "영문" in errors and "b: desc 가 너무 짧다" in errors and "6명까지" in errors


def test_square_dims_are_accepted_for_cast_photos(tmp_path: Path) -> None:
    files = {"klein": tmp_path / "k.gguf", "klein_text": tmp_path / "q.gguf", "klein_vae": tmp_path / "v.safetensors"}
    cmd = img_commands.build(tmp_path / "sd-cli", files, prompt="P", out=tmp_path / "o.png", dims=(1024, 1024))
    assert cmd[cmd.index("-W") + 1] == "1024" == cmd[cmd.index("-H") + 1]
    with pytest.raises(ValueError):
        img_commands.build(tmp_path / "sd-cli", files, prompt="P", out=tmp_path / "o.png", dims=(900, 900))


def test_finish_cast_glues_a_group_photo_and_hands_back_a_cast(tmp_path: Path) -> None:
    from PIL import Image

    paths = []
    for i, color in enumerate(["red", "blue", "green", "white"]):
        p = tmp_path / f"m{i}.png"
        Image.new("RGB", (64, 64), color).save(p)
        paths.append(str(p))
    job = {"folder": str(tmp_path), "shots": [{"shot": f"m{i}", "chosen": p, "role": "r", "desc": "d"} for i, p in enumerate(paths)]}
    fr.finish_cast(job)
    group = Image.open(job["cast"]["group"]["image"])
    assert group.size == (1024, 1024) and job["cast"]["group"]["kind"] == "group" and job["cast"]["m0"]["image"] == paths[0]
    assert group.getpixel((700, 700))[0] > 200 and group.getpixel((100, 100)) == (255, 0, 0)  # 2×2 자리
    job2 = {"folder": str(tmp_path), "shots": [{"shot": "a", "chosen": paths[0]}, {"shot": "b", "chosen": None}]}
    fr.finish_cast(job2)
    assert "group" not in job2["cast"] and "['b']" in job2["group_why"]


def test_the_cast_tool_checks_members_before_drawing(tmp_path: Path) -> None:
    tools = GenVideoTools(_Config(tmp_path), resolve=lambda raw: Path(raw), packs=_Packs())
    out = tools.mv_cast({"members": [{"name": "a", "desc": "man"}]})
    assert out["ok"] is False and "너무 짧다" in out["error"] and tools._frames is None
