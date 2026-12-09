"""three.js 스킬을 기본으로 붙이고 디자인 스킬과 짝짓는다 (2026-12-07 대표).

양쪽을 본다: 웹 페이지에 three.js · WebGL 을 부탁하면 붙고, 블렌더 · 3D 팩의 「3D 애니메이션」에는 붙지 않는다.
"""
from pathlib import Path

from alture_jarvis import skills
from alture_jarvis.skill_domains import DOMAINS

SKILL = Path(__file__).resolve().parents[1] / "skills" / "vendor" / "alture" / "threejs-motion" / "SKILL.md"


def names(prompt):
    return [name for name, _ in skills.match_skills(prompt, limit=5)]


def test_the_bakery_request_gets_design_and_motion_together():
    got = names("동네 빵집 랜딩 페이지를 만들어 줘. 첫 화면은 three.js 로 바람에 흔들리는 밀밭 애니메이션")
    assert "threejs-motion" in got and "frontend-design" in got


def test_english_and_webgl_words_also_open_it():
    assert "threejs-motion" in names("Build a landing page with a three.js hero animation")
    assert "threejs-motion" in names("소개 페이지에 WebGL 로 3D 배경을 만들어 줘")


def test_blender_or_3d_pack_animation_does_not_pull_the_web_skill():
    for prompt in ("블렌더로 캐릭터 3D 애니메이션 만들어 줘", "이 그림을 3D 모델로 만들어 줘", "3D 프린트 파일 만들어 줘"):
        assert "threejs-motion" not in names(prompt), prompt


def test_the_skill_ships_and_names_its_design_partner():
    text = SKILL.read_text(encoding="utf8")
    assert text.startswith("---\nname: threejs-motion\n")
    assert "frontend-design" in text
    # 12-07 시험 페이지에서 잡은 흠: 장면을 만들기 전에 그리기를 시작하면 const 를 못 써서 페이지가 멈춘다
    assert text.index("// … 여기에 장면") < text.index("play();\nframe(performance.now());")
    assert any("threejs-motion" in domain.skills for domain in DOMAINS)


def test_the_entry_skill_bridges_the_harvested_examples_locally():
    # 들인 CloudAI-X 13개의 예시는 `from 'three'` · jsdelivr 를 쓴다 — 입구 스킬이 importmap 으로 로컬 파일에 잇는다
    text = SKILL.read_text(encoding="utf8")
    assert '"three": "./vendor/three.module.js"' in text and "import * as THREE from 'three';" in text
    assert "https://cdn" not in text and "unpkg.com" not in text
    harvested = SKILL.parents[2] / "threejs"
    assert (harvested / "LICENSE").is_file() and (harvested / "SOURCE.json").is_file()
    assert len(list(harvested.glob("threejs-*/SKILL.md"))) == 13
