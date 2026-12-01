"""Pixal3D 를 trellis.cpp 로(11-24 · 대표 「NAF 받기 허락」) — 무게가 없으면 넣기 전에 막고, NAF 가 없으면 --no-naf · 영수증에 남김.
계기: 운영 모델 폴더(trellis2-gguf/q8)에 Pixal3D 무게가 없는데도 model=pixal3d 를 받아 실행기 안에서 죽을 자리였다."""
from __future__ import annotations

from pathlib import Path

import pytest

from alture_jarvis.gen3d.runner import PIXAL3D_FILES, PIXAL3D_NAF, Gen3DError, Gen3DRunner, Job


def _runner(tmp_path: Path, monkeypatch, files=(), naf=False) -> Gen3DRunner:
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    for name in files:
        (models / name).write_bytes(b"x")
    if naf:
        (models / PIXAL3D_NAF).write_bytes(b"x")
    r = Gen3DRunner(tmp_path / "out", tmp_path / "bin", models)
    monkeypatch.setattr(r, "ready", lambda: [])
    monkeypatch.setattr(r, "memory_problems", lambda *a, **k: [])
    monkeypatch.setattr(r, "_start_next_locked", lambda: None)
    return r


def _img(tmp_path: Path) -> Path:
    p = tmp_path / "a.png"
    p.write_bytes(b"\x89PNG")
    return p


def test_pixal3d_without_weights_is_refused_with_names(tmp_path, monkeypatch):
    r = _runner(tmp_path, monkeypatch, files=PIXAL3D_FILES[:2])
    with pytest.raises(Gen3DError) as exc:
        r.submit(_img(tmp_path), model="pixal3d")
    assert "not_ready" in str(exc.value) and "pixal3d_shape_flow_1024.gguf" in str(exc.value)
    assert "pixal3d_ss_flow.gguf" not in str(exc.value)          # 있는 것은 빠졌다고 안 함


def test_trellis_does_not_need_pixal3d_weights(tmp_path, monkeypatch):
    r = _runner(tmp_path, monkeypatch)
    assert r.submit(_img(tmp_path), model="trellis")


def _job(model: str) -> Job:
    return Job("g3_x", Path("."), Path("a.png"), 1024, model, 42, None, ["glb"], 100.0)


def test_no_naf_flag_only_when_naf_missing(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    without = _runner(tmp_path / "a", monkeypatch, files=PIXAL3D_FILES)
    cmd = without._command(_job("pixal3d"), Path("trellis-cli.exe"), Path("o.glb"))
    assert cmd[-1] == "--no-naf"
    assert without._model_block(_job("pixal3d"))["naf"] is False
    assert "naf_note" in without._model_block(_job("pixal3d"))

    (tmp_path / "b").mkdir()
    with_naf = _runner(tmp_path / "b", monkeypatch, files=PIXAL3D_FILES, naf=True)
    cmd = with_naf._command(_job("pixal3d"), Path("trellis-cli.exe"), Path("o.glb"))
    assert "--no-naf" not in cmd and cmd[cmd.index("--model") + 1] == "pixal3d"
    block = with_naf._model_block(_job("pixal3d"))
    assert block["naf"] is True and "Apache-2.0" in block["license"] and "naf_note" not in block

    # TRELLIS.2 에는 NAF 가 없어도 붙이지 않는다(그 실행기 옵션은 pixal3d 전용)
    assert "--no-naf" not in without._command(_job("trellis"), Path("trellis-cli.exe"), Path("o.glb"))
    assert "naf" not in without._model_block(_job("trellis"))


def _tiny_glb(path: Path, *, with_scene: bool = True) -> None:
    import json
    import struct

    import numpy as np

    pos = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 2]], np.float32)          # 키가 z 로 2(누운 꼴)
    idx = np.array([0, 1, 2], np.uint32)
    binary = pos.tobytes() + idx.tobytes()
    gltf = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(binary)}],
            "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 12}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                          {"bufferView": 1, "componentType": 5125, "count": 3, "type": "SCALAR"}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}]}
    if with_scene:
        gltf["nodes"], gltf["scenes"], gltf["scene"] = [{"mesh": 0}], [{"nodes": [0]}], 0
    body = json.dumps(gltf).encode()
    body += b" " * (-len(body) % 4)
    chunks = struct.pack("<II", len(body), 0x4E4F534A) + body + struct.pack("<II", len(binary), 0x004E4942) + binary
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks)


@pytest.mark.parametrize("with_scene", [True, False])
def test_upright_rotation_is_the_measured_matrix_and_idempotent(tmp_path, with_scene):
    import numpy as np

    from alture_jarvis.gen3d.glb import read_glb, wrap_root_rotation
    from alture_jarvis.gen3d.runner import PIXAL3D_UPRIGHT

    p = tmp_path / "a.glb"
    _tiny_glb(p, with_scene=with_scene)
    before = read_glb(p).positions.copy()
    assert wrap_root_rotation(p, PIXAL3D_UPRIGHT, "sonjari_pixal3d_upright") == {"rotation": list(PIXAL3D_UPRIGHT)}
    assert wrap_root_rotation(p, PIXAL3D_UPRIGHT, "sonjari_pixal3d_upright") == {"skipped": "already"}
    after = read_glb(p).positions
    want = before @ np.array([[-1, 0, 0], [0, 0, -1], [0, -1, 0]], float).T   # 11-24 칸 겹침 1등 회전
    assert np.allclose(after, want, atol=1e-6)
    assert np.isclose(after[:, 1].min(), -2.0)                                    # 누운 키(z 2)가 세로(y)로


def test_pixal3d_jobs_get_upright_and_trellis_jobs_do_not():
    # 실행기를 안 돌리고도 갈래를 확인: 굽기 직후 자리에 model 조건으로 붙어 있다
    src = Path(__import__("alture_jarvis.gen3d.runner", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    seg = src[src.index("elif job.error is None and rc == 0 and out_glb.is_file():"):][:600]
    assert 'if job.model == "pixal3d":' in seg and "wrap_root_rotation(out_glb, PIXAL3D_UPRIGHT" in seg
    assert seg.index("wrap_root_rotation") < seg.index("job.receipt = self._receipt(job, out_glb)")


def test_pack_pixal3d_dir_is_linked_into_models_on_submit(tmp_path, monkeypatch):
    # 손님: 팩이 Pixal3D 무게를 따로(`pixal3d/`) 받아 둔다 → pixal3d 로 구울 때 모델 폴더에 하드링크로 이어 붙는다
    import os

    pix = tmp_path / "pixal3d"
    pix.mkdir()
    for name in (*PIXAL3D_FILES, PIXAL3D_NAF):
        (pix / name).write_bytes(name.encode())
    r = _runner(tmp_path, monkeypatch)
    r.pixal3d_dir = pix
    assert r.submit(_img(tmp_path), model="pixal3d")
    for name in (*PIXAL3D_FILES, PIXAL3D_NAF):
        linked = tmp_path / "models" / name
        assert linked.read_bytes() == name.encode() and os.stat(linked).st_nlink >= 2   # 복사가 아니라 링크
    assert r.link_pixal3d() == {"linked": [], "failed": []}                              # 두 번째는 할 일 없음


def test_trellis_submit_does_not_link_pixal3d(tmp_path, monkeypatch):
    pix = tmp_path / "pixal3d"
    pix.mkdir()
    (pix / PIXAL3D_FILES[0]).write_bytes(b"x")
    r = _runner(tmp_path, monkeypatch)
    r.pixal3d_dir = pix
    r.submit(_img(tmp_path), model="trellis")
    assert not (tmp_path / "models" / PIXAL3D_FILES[0]).exists()


def test_pack_places_judges_pixal3d_entry_by_its_own_files(tmp_path):
    from types import SimpleNamespace

    from alture_jarvis.pack_places import _gen3d

    models = tmp_path / "q8root"
    (models / "q8").mkdir(parents=True)
    for name in ("birefnet.gguf", "dinov3.gguf", "ss_flow.gguf", "ss_dec.gguf", "shape_dec.gguf", "tex_dec.gguf"):
        (models / "q8" / name).write_bytes(b"x")
    cfg = SimpleNamespace(gen3d_models_dir=str(models), gen3d_pixal3d_dir="", gen3d_bin_dir="")
    pix_entry = {"id": "pixal3d-q8", "kind": "weights"}
    assert _gen3d(cfg, {"id": "trellis2-q8", "kind": "weights"}, "win32") == models / "q8"
    assert _gen3d(cfg, pix_entry, "win32") is None                       # TRELLIS 만 있으면 Pixal3D 는 「없음」 → 받는다
    for name in PIXAL3D_FILES:
        (models / "q8" / name).write_bytes(b"x")
    assert _gen3d(cfg, pix_entry, "win32") == models / "q8"
