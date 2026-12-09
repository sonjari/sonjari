import numpy as np
from PIL import Image
from alture_jarvis.gen3d.char import faceparts as fp


def test_matte_removes_skin_and_keeps_composite_and_real_ink():
    col = np.array([28, 38, 51])
    bg = np.array([221, 166, 130])
    mask = np.zeros((20, 20), bool)
    mask[5:15, 5:15] = True
    a = np.full((20, 20, 3), bg, dtype=np.uint8)
    a[mask] = col
    from alture_jarvis.gen3d.char.color import linear, srgb

    mixed = np.rint(255 * srgb((linear(bg / 255) + linear(col / 255)) / 2)).astype(
        np.uint8
    )
    a[5, 5:15] = mixed
    a[10, 5] = [15, 30, 170]
    rgba, stats = fp.edge_matte(a, np.full_like(a, bg), mask)
    assert stats["after"] < stats["before"] and stats["corrected"] >= 8
    np.testing.assert_allclose(rgba[5, 8, :3], col, atol=3)
    assert 122 <= rgba[5, 8, 3] <= 134
    np.testing.assert_array_equal(rgba[10, 5, :3], a[10, 5])
    assert rgba[2, 2, 3] == 0 and rgba[8, 8, 3] == 255
    alpha = float(rgba[5, 8, 3]) / 255
    composite = 255 * srgb(
        linear(rgba[5, 8, :3] / 255) * alpha + linear(bg / 255) * (1 - alpha)
    )
    np.testing.assert_allclose(composite, mixed, atol=2)


def test_whole_pair_rejects_misalignment_and_accepts_repaint():
    from PIL import ImageDraw
    import pytest

    a = Image.new("RGBA", (200, 200))
    ImageDraw.Draw(a).ellipse((45, 15, 156, 189), fill=(224, 160, 120, 255))
    a = np.array(a)
    b = a.copy()
    b[..., 0] //= 2
    assert fp.redraw_alignment(a, b)["silhouette_iou"] == 1
    with pytest.raises(ValueError):
        fp.redraw_alignment(np.roll(a, 4, axis=1), b)


def test_redraw_iris_stays_above_skin_and_below_outer_lid():
    assert 0 < fp.REDRAW_OFFSETS["iris"] < fp.REDRAW_OFFSETS["line"][1]
    assert fp.REDRAW_OFFSETS["iris"] < fp.REDRAW_OFFSETS["highlight"] < 0.005


def test_plate_boundary_is_filtered_once():
    rgb = np.full((13, 13, 3), 220, np.uint8)
    keep = np.zeros((13, 13), bool)
    keep[4:9, 4:9] = True
    rgb[keep] = 30
    tex, _ = fp.edge_matte(rgb, np.full_like(rgb, 220), keep)
    # At the UV boundary the quad itself supplies coverage. The filter should
    # sample the same ink and opacity on both sides of that texel boundary.
    np.testing.assert_array_equal(tex[6, 3], tex[6, 4])
    assert tex[6, 2, 3] == 0


def test_glint_falloff_and_one_pixel_stroke_keep_their_coverage():
    rgb = np.full((14, 14, 3), 35, np.uint8)
    mask = np.zeros((14, 14), bool)
    mask[4:9, 4:9] = True
    rgb[mask] = 240
    rgb[4, 4:9] = 145
    rgba, stats = fp.edge_matte(rgb, None, mask)
    np.testing.assert_array_equal(rgba[mask, :3], rgb[mask])
    assert stats["corrected"] == 0
    mask[:, 6:] = False
    mask[:, :5] = False
    rgba, _ = fp.edge_matte(rgb, None, mask)
    assert rgba[6, 4, 3] == rgba[6, 5, 3] > 0


def test_eyelid_ink_keeps_brown_strokes_and_releases_skin_shadow():
    yy, xx = np.indices((80, 120))
    # A smooth one-sided shade has no stroke centre. A brown crease does.
    bg = np.uint8(85 + yy)
    rgb = np.stack((bg + 30, bg, bg - 20), axis=-1)
    candidate = (xx >= 12) & (xx < 100) & (yy > 15) & (yy < 51)
    crease = candidate & (abs(yy - 26 - xx // 25) <= 1)
    rgb[crease] = [74, 53, 39]
    result = fp.lid_ink(rgb, candidate, 86)
    assert np.all(result[crease])
    assert not result[candidate & ~crease].any()


def lab(monkeypatch):
    from pathlib import Path

    out = (
        Path(__file__).resolve().parents[3]
        / "generated_reports"
        / "char3d_1204"
        / "replay_w9"
        / "lora"
    )
    monkeypatch.syspath_prepend(str(out))


def test_only_completed_factory_flux2_enters_training(monkeypatch):
    lab(monkeypatch)
    from prepare import eligible

    assert eligible({"결과": "통과", "그림 모델": "flux2"})
    assert not eligible({"결과": "통과", "그림 모델": "flux3"})
    assert not eligible({"결과": "1단계 문 실패", "그림 모델": "flux2"})


def test_adapter_identity_frozen_base_and_sparse_coordinates(monkeypatch):
    import torch
    from torch import nn

    lab(monkeypatch)
    from adapter import attach

    class Sparse:
        def __init__(self, feats, coords):
            self.feats, self.coords = feats, coords

        def replace(self, feats):
            return Sparse(feats, self.coords)

    class Layer(nn.Linear):
        def forward(self, x):
            return x.replace(super().forward(x.feats))

    model = nn.Module()
    model.blocks = nn.ModuleList([nn.Module()])
    block = model.blocks[0]
    block.attn = Layer(12, 12)
    block.mlp = nn.Linear(12, 12)
    model.out = nn.Linear(12, 1)
    x = Sparse(torch.eye(12), torch.arange(12))
    old = block.attn(x).feats.detach().clone()
    targets = attach(model, 4)
    assert len(targets) == 2
    assert not block.attn.weight.requires_grad and not model.out.weight.requires_grad
    y = block.attn(x)
    assert torch.equal(y.feats, old) and y.coords is x.coords
    opt = torch.optim.SGD([v for v in model.parameters() if v.requires_grad], lr=1.0)
    loss = (block.mlp(y.feats) - 1).square().mean()
    loss.backward()
    opt.step()
    assert (block.mlp(block.attn(x).feats) - 1).square().mean() < loss


def test_train_config_one_front_official_encoder(monkeypatch):
    lab(monkeypatch)
    from train_colour import config, DINO

    cfg = config()
    assert cfg["dataset"]["args"]["num_views"] == 1
    assert cfg["trainer"]["args"]["image_cond_model"]["args"]["model_name"] == DINO


def test_factory_marker_stops_before_cuda_query(tmp_path, monkeypatch):
    import pytest

    lab(monkeypatch)
    import train_colour as tc

    marker = tmp_path / "factory"
    monkeypatch.setattr(tc, "FACTORY", marker)
    monkeypatch.setenv("WSL_DISTRO_NAME", "lora")
    queries = []

    def available():
        queries.append("query")
        return True

    monkeypatch.setattr(tc.torch.cuda, "is_available", available)
    monkeypatch.setattr(tc.torch.cuda, "get_device_name", lambda _: "RTX 3090")
    marker.touch()
    with pytest.raises(RuntimeError, match="factory"):
        tc.check_gpu()
    assert not queries
    marker.unlink()
    tc.check_gpu()
    assert len(queries) == 1


def test_sparse_pair_requires_same_sites_and_handles_reordering(monkeypatch):
    import torch
    import pytest

    lab(monkeypatch)
    from train_colour import align_sites

    sites = torch.tensor([[0, 4, 0, 0], [0, 1, 0, 0], [0, 3, 0, 0]])
    order = [2, 0, 1]
    values = torch.tensor([[14], [11], [13]])
    assert torch.equal(align_sites(sites, sites[order], values[order]), values)
    with pytest.raises(ValueError):
        align_sites(sites, sites[[2, 0, 2]], values)
