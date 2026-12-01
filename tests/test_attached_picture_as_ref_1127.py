"""대화에 붙인 사진을 그림 도구의 참고 그림으로 쓸 수 있게 파일로 남긴다 (2026-11-27 · 맥 실물 11-26).

붙인 사진은 모델에게 base64 로만 가고 파일로 남지 않아, 「이 사진을 바탕으로 그려 줘」에서 gen_image refs(이 PC 경로만 받는다)로
넘길 수 없었다. 그림 출력 뿌리 안 `_refs/attached_…/` 에 쓰고, 모델에게 그 경로를 사실로 알린다.

양방향:
- 해야 할 것: 그림만 · 같은 바이트는 한 번 · 최대 3장 · 그림 도구가 그 경로를 참고 그림으로 받는다 · 모델 글에 경로가 들어간다.
- 하면 안 되는 것: 문서 첨부를 그림으로 씀 · 그림 도구가 없는 기기에 사본을 쌓음 · 이름의 경로 조각으로 뿌리 밖에 씀.
"""
from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

from alture_jarvis.runtime import JarvisRuntime, attached_pictures_note, keep_attached_pictures

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 40
JPG = b"\xff\xd8\xff\xe0" + b"y" * 40


def _att(name: str, mime: str, raw: bytes, data_url: bool = False) -> dict:
    encoded = base64.b64encode(raw).decode("ascii")
    return {"name": name, "mime_type": mime, "data_base64": f"data:{mime};base64,{encoded}" if data_url else encoded}


def test_pictures_are_written_under_the_image_root_once_each(tmp_path: Path) -> None:
    payload = {"attachments": [
        _att("고양이 사진.png", "image/png", PNG),
        _att("same.png", "image/png", PNG),  # 같은 바이트(붙여넣기 두 통로)
        _att("메모.txt", "text/plain", b"hello"),
        _att("../../밖.jpg", "image/jpeg", JPG, data_url=True),
    ]}
    kept = keep_attached_pictures(tmp_path / "genimage", "job-1234abcd", payload)
    assert len(kept) == 2
    root = (tmp_path / "genimage" / "_refs").resolve()
    for path in kept:
        assert path.resolve().is_relative_to(root), path  # 이름의 「../」 로 뿌리 밖에 안 쓴다
    assert kept[0].read_bytes() == PNG and kept[0].suffix == ".png" and "고양이" in kept[0].name
    assert kept[1].read_bytes() == JPG and kept[1].suffix == ".jpg"


def test_at_most_three_pictures(tmp_path: Path) -> None:
    payload = {"attachments": [_att(f"p{i}.png", "image/png", PNG + bytes([i])) for i in range(5)]}
    assert len(keep_attached_pictures(tmp_path, "j", payload)) == 3


def test_no_pictures_no_folder(tmp_path: Path) -> None:
    assert keep_attached_pictures(tmp_path, "j", {"attachments": [_att("a.pdf", "application/pdf", b"%PDF")]}) == []
    assert not (tmp_path / "_refs").exists()


def test_the_note_names_the_paths_and_the_tool_arguments(tmp_path: Path) -> None:
    note = attached_pictures_note([tmp_path / "1_cat.png"])
    assert str(tmp_path / "1_cat.png") in note and "refs" in note and "image_path" in note


def test_a_device_without_picture_tools_keeps_nothing(tmp_path: Path) -> None:
    payload = {"attachments": [_att("cat.png", "image/png", PNG)]}
    runner = SimpleNamespace(out_root=tmp_path / "genimage")
    off = SimpleNamespace(genimage_tools=SimpleNamespace(active_ollama_tools=[], runner=runner),
                          gen3d_tools=SimpleNamespace(enabled=lambda: False))
    assert JarvisRuntime._keep_attached_pictures(off, "j", payload) == []
    on = SimpleNamespace(genimage_tools=SimpleNamespace(active_ollama_tools=[{"x": 1}], runner=runner),
                         gen3d_tools=SimpleNamespace(enabled=lambda: False))
    kept = JarvisRuntime._keep_attached_pictures(on, "j", payload)
    assert len(kept) == 1 and kept[0].is_file()


def test_gen_image_accepts_the_kept_picture_as_a_ref(tmp_path: Path) -> None:
    from alture_jarvis.genimage_tools import GenImageTools

    kept = keep_attached_pictures(tmp_path / "genimage", "j", {"attachments": [_att("cat.png", "image/png", PNG)]})
    seen: dict = {}

    class _Runner:
        out_root = tmp_path / "genimage"

        def ready(self) -> dict:
            return {"ok": True, "problems": []}

        def generate(self, prompt: str, **kw) -> dict:
            seen.update(kw)
            return {"ok": True}

    tools = GenImageTools.__new__(GenImageTools)
    tools._resolve = lambda raw: Path(raw)
    tools._runner = _Runner()
    tools.publish = None
    out = tools.gen_image({"prompt": "clean product photo", "refs": [str(kept[0])]})
    assert out["ok"] and seen["refs"] == [kept[0]]
