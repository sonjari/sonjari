"""1024 판에서 색칠이 512 로 조용히 떨어지던 것(11-28) — 실행기 기록에서 읽어 영수증에 남긴다. 실제 로그 꼴 표본."""
from alture_jarvis.gen3d.progress import StageTracker, texture_res_report

DROPPED = """[5/7] FlexiDualGrid shape decode -> mesh @res1024
      decoded voxels @res1024 = 10116263
[6/7] texture SLAT flow + PBR decode  (res-512 texture on res-1024 mesh)
      res-512 tex-guide decode: 2548375 voxels
      PBR voxels=2548375 @res512
[7/7] write C:/x/a.glb
"""
KEPT = """[5/7] FlexiDualGrid shape decode -> mesh @res1024
      decoded voxels @res1024 = 5717188
[6/7] texture SLAT flow + PBR decode
      PBR voxels=5717188 @res1024
[7/7] write C:/x/a.glb
"""
LOW = """[5/7] FlexiDualGrid shape decode -> mesh @res512
      decoded voxels @res512 = 100
[6/7] texture SLAT flow + PBR decode
      PBR voxels=100 @res512
"""
NONE = "[4/7] shape SLAT flow\n[5/7] something\n"


def _read(text, requested=1024):
    t = StageTracker()
    t.feed_text(text)
    return texture_res_report(requested, t.mesh_res, t.texture_res, t.texture_drop_note)


def test_dropped_run_says_so():
    block, line = _read(DROPPED)
    assert block["texture_res"] == 512 and block["mesh_res"] == 1024 and block["dropped"] is True
    assert line and "512" in line and "떨어졌" in line
    assert block["log_note"] == "res-512 texture on res-1024 mesh"


def test_kept_run_is_silent():
    block, line = _read(KEPT)
    assert line is None and block["texture_res"] == 1024 and "dropped" not in block


def test_512_job_not_flagged():
    block, line = _read(LOW, requested=512)
    assert line is None and block["texture_res"] == 512


def test_unknown_stays_unknown():
    block, line = _read(NONE)
    assert line is None and block["texture_res"] is None  # 1024 라고 지어 적지 않는다
