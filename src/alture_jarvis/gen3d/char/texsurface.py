# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""First-hit orthographic correspondence and lossless replacement of embedded PBR images."""

import io
import json
import struct
from pathlib import Path
import numpy as np
from PIL import Image
from ..glb import _chunks, read_glb


def raster(xyz, faces, shape):
    """Return frontmost face and barycentric weights at pixel centres (larger z is nearer)."""
    h, w = shape
    depth = np.full(h * w, -np.inf)
    owner = np.full(h * w, -1, np.int32)
    weights = np.zeros((h * w, 3), np.float32)
    for start in range(0, len(faces), 1024):
        tri = xyz[faces[start : start + 1024]]
        u, v, z = tri.transpose(2, 0, 1)
        left = np.maximum(0, np.ceil(u.min(1)).astype(int))
        top = np.maximum(0, np.ceil(v.min(1)).astype(int))
        width = (np.minimum(w - 1, np.floor(u.max(1)).astype(int)) - left + 1).clip(0)
        height = (np.minimum(h - 1, np.floor(v.max(1)).astype(int)) - top + 1).clip(0)
        counts = width * height
        idx = np.repeat(np.arange(len(tri)), counts)
        off = np.arange(len(idx)) - np.repeat(counts.cumsum() - counts, counts)
        x, y = left[idx] + off % width[idx], top[idx] + off // width[idx]
        a, b, c = u.T
        d, e, f = v.T
        den = (b - a) * (f - d) - (e - d) * (c - a)
        valid = abs(den[idx]) > 1e-10
        idx, x, y = idx[valid], x[valid], y[valid]
        s = ((x - a[idx]) * (f - d)[idx] - (y - d[idx]) * (c - a)[idx]) / den[idx]
        t = ((y - d[idx]) * (b - a)[idx] - (x - a[idx]) * (e - d)[idx]) / den[idx]
        bary = np.stack((1 - s - t, s, t), axis=1)
        hit = bary.min(1) >= -1e-7
        idx, bary, pix = idx[hit], bary[hit], y[hit] * w + x[hit]
        dist = (z[idx] * bary).sum(1)
        np.maximum.at(depth, pix, dist)
        near = depth[pix] == dist
        owner[pix[near]] = start + idx[near]
        weights[pix[near]] = bary[near]
    return owner.reshape(shape), weights.reshape(h, w, 3)


class View:
    def __init__(self, mesh, size, angle=0):
        p = mesh.positions
        lo, hi = mesh.bbox
        x, y, z = (p - (lo + hi) / 2).T
        scale = size / (hi[1] - lo[1])
        a = np.radians(angle)
        xyz = np.column_stack(
            (
                (x * np.cos(a) - z * np.sin(a)) * scale + (size - 1) / 2,
                -y * scale + (size - 1) / 2,
                (x * np.sin(a) + z * np.cos(a)) * scale,
            )
        )
        faces, bary = raster(xyz, mesh.faces, (size, size))
        self.valid = faces >= 0
        ids = mesh.faces[faces[self.valid]]
        weights = bary[self.valid]
        self.uv = (mesh.uv[ids] * weights[:, :, None]).sum(1)
        self.front = np.column_stack(
            (
                (x[ids] * weights).sum(1) * scale + (size - 1) / 2,
                (xyz[ids, 1] * weights).sum(1),
                (z[ids] * weights).sum(1) * scale,
            )
        )
        self.depth = np.full(faces.shape, -np.inf)
        self.depth[self.valid] = self.front[:, 2]
        self._footprints = {}

    def footprint(self, shape):
        h, w = shape[:2]
        if (h, w) not in self._footprints:
            pos = self.uv * [w, h] - 0.5
            a, b = np.floor(pos).astype(int).T
            u, v = (pos - np.floor(pos)).T
            ids = np.stack(
                [
                    ((b + dy) % h) * w + (a + dx) % w
                    for dx, dy in [(0, 0), (1, 0), (0, 1), (1, 1)]
                ],
                axis=1,
            )
            weights = np.stack(
                ((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v), axis=1
            )
            self._footprints[h, w] = ids.astype(np.int32), weights.astype(np.float32)
        return self._footprints[h, w]

    def render(self, atlas):
        ids, weights = self.footprint(atlas.shape)
        out = np.zeros((*self.valid.shape, 3), np.uint8)
        out[self.valid] = np.rint(
            (atlas.reshape(-1, 3)[ids] * weights[:, :, None]).sum(1)
        ).clip(0, 255)
        return out

    def project(self, atlas, mask, desired, protected, side=None):
        """Weighted texel votes. Exclude every contributor to a protected visible pixel."""
        ids, weights = self.footprint(atlas.shape)
        deny = protected[self.valid]
        blocked = np.zeros(atlas.shape[:2], bool).ravel()
        blocked[ids[deny][weights[deny] > 0]] = True
        sel = mask[self.valid]
        colors = desired[self.valid][sel]
        keys, ws = ids[sel], weights[sel]
        if side is not None:
            extra, extra_w, extra_rgb = side
            keys = np.concatenate((keys, extra))
            ws = np.concatenate((ws, extra_w))
            colors = np.concatenate((colors, extra_rgb))
        active = ws > 0
        unique, inv = np.unique(keys[active], return_inverse=True)
        inv = inv.ravel()
        weights = ws[active]
        total = np.bincount(inv, weights=weights)
        values = np.stack(
            [
                np.bincount(inv, weights=(ws * colors[:, i, None])[active]) / total
                for i in range(3)
            ],
            axis=1,
        )
        keep = ~blocked[unique]
        candidate = atlas.copy()
        candidate.reshape(-1, 3)[unique[keep]] = np.rint(values[keep]).clip(0, 255)
        return candidate

    def match_visible(self, atlas, mask, desired, locked, coverage, *, bounded=False):
        """Invert bilinear attenuation on writable texels while keeping locked contributors exact."""
        ids, weights = self.footprint(atlas.shape)
        sel = mask[self.valid]
        keys = ids[sel]
        ws = weights[sel]
        mutable = (ws > 0) & ~locked[keys]
        if not mutable.any():
            return atlas
        unique, inv = np.unique(keys[mutable], return_inverse=True)
        w = ws[mutable]
        inv = inv.ravel()
        rows = np.where(mutable)[0]
        # Thin opaque ink is sampled less often than the surrounding erased skin.
        w = w * (1 + 24 * coverage[self.valid][sel][rows] ** 2)
        total = np.bincount(inv, weights=w)
        base = atlas.reshape(-1, 3)
        values = base[unique].astype(float)
        target = desired[self.valid][sel].astype(float)
        lower, upper = 0, 255
        if bounded:
            # Front-only inversion otherwise overcompensates with white/black
            # texels visible at oblique angles. Bound by local drawing pigments.
            lower = np.full(values.shape, 255.0)
            upper = np.zeros_like(lower)
            np.minimum.at(lower, inv, target[rows])
            np.maximum.at(upper, inv, target[rows])
        for _ in range(20):
            residual = target - (base[keys] * ws[:, :, None]).sum(1)
            change = np.stack(
                [np.bincount(inv, weights=w * c[rows]) / total for c in residual.T],
                axis=1,
            )
            values = np.clip(values + change * 0.75, lower, upper)
            base[unique] = np.rint(values).astype(np.uint8)
        return atlas


class Material:
    def __init__(self, path):
        self.mesh = read_glb(path)
        self.doc, self.binary = _chunks(Path(path).read_bytes())
        doc = self.doc
        prim = [p for m in doc["meshes"] for p in m["primitives"]]
        if any("targets" in p or p.get("mode", 4) != 4 for p in prim) or any(
            "skin" in n for n in doc.get("nodes", [])
        ):
            raise ValueError("정면 정지 삼각형 얼굴 메쉬가 필요하다")
        materials = {p.get("material") for p in prim}
        if (
            len(materials) != 1
            or None in materials
            or any("TEXCOORD_0" not in p["attributes"] for p in prim)
        ):
            raise ValueError("같은 UV 재질을 쓰는 얼굴 GLB가 필요하다")
        material = doc["materials"][materials.pop()]
        self.pbr = material["pbrMetallicRoughness"]
        if (
            material.get("alphaMode", "OPAQUE") != "OPAQUE"
            or not np.allclose(self.pbr.get("baseColorFactor", [1, 1, 1, 1]), 1)
            or any("COLOR_0" in p["attributes"] for p in prim)
        ):
            raise ValueError(
                "투명도·꼭짓점 색 또는 바탕색 배율이 있는 얼굴은 확인이 필요하다"
            )
        self.images = {}
        for key in ("baseColorTexture", "metallicRoughnessTexture"):
            info = self.pbr.get(key)
            if not info:
                if key == "baseColorTexture":
                    raise ValueError("내장 바탕색 텍스처가 필요하다")
                continue
            if info.get("texCoord", 0) != 0 or info.get("extensions"):
                raise ValueError("UV 변환이 있는 재질은 확인이 필요하다")
            tex = doc["textures"][info["index"]]
            idx = (
                tex.get("extensions", {})
                .get("EXT_texture_webp", {})
                .get("source", tex.get("source"))
            )
            if idx is None or "bufferView" not in doc["images"][idx]:
                raise ValueError("GLB 안에 저장한 얼굴 그림이 필요하다")
            view = doc["bufferViews"][doc["images"][idx]["bufferView"]]
            pos = view.get("byteOffset", 0)
            with Image.open(
                io.BytesIO(self.binary[pos : pos + view["byteLength"]])
            ) as im:
                self.images[key] = np.array(im.convert("RGBA"))
        self.base = self.images["baseColorTexture"][:, :, :3].copy()
        if "metallicRoughnessTexture" in self.images:
            self.orm = self.images["metallicRoughnessTexture"][:, :, :3].copy()
        else:
            self.orm = np.empty_like(self.base)
            self.orm[:] = np.rint(
                np.array(
                    [
                        1,
                        self.pbr.get("roughnessFactor", 1),
                        self.pbr.get("metallicFactor", 1),
                    ]
                )
                * 255
            )

    def save(self, path, base, orm):
        import copy

        doc = copy.deepcopy(self.doc)
        binary = bytearray(self.binary)
        mat = next(p["material"] for m in doc["meshes"] for p in m["primitives"])
        pbr = doc["materials"][mat]["pbrMetallicRoughness"]
        for key, arr in (("baseColorTexture", base), ("metallicRoughnessTexture", orm)):
            orig = self.images.get(key)
            if orig is not None and np.array_equal(orig[:, :, :3], arr):
                continue
            rgba = (
                np.full((*arr.shape[:2], 4), 255, np.uint8)
                if orig is None
                else orig.copy()
            )
            rgba[:, :, :3] = arr
            stream = io.BytesIO()
            Image.fromarray(rgba).save(stream, format="PNG")
            payload = stream.getvalue()
            binary.extend(bytes(-len(binary) % 4))
            offset = len(binary)
            binary.extend(payload)
            doc["bufferViews"].append(
                dict(buffer=0, byteOffset=offset, byteLength=len(payload))
            )
            doc["images"].append(
                dict(bufferView=len(doc["bufferViews"]) - 1, mimeType="image/png")
            )
            if key not in pbr:
                pbr[key] = {}
                pbr["metallicFactor"] = pbr["roughnessFactor"] = 1.0
            old = doc["textures"][
                pbr.get(key, {}).get("index", pbr["baseColorTexture"]["index"])
            ]
            tex = {"source": len(doc["images"]) - 1}
            if "sampler" in old:
                tex["sampler"] = old["sampler"]
            doc["textures"].append(tex)
            pbr[key]["index"] = len(doc["textures"]) - 1
        doc["buffers"][0]["byteLength"] = len(binary)
        binary.extend(bytes(-len(binary) % 4))
        header = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
        header += b" " * (-len(header) % 4)
        chunks = (
            struct.pack("<II", len(header), 0x4E4F534A)
            + header
            + struct.pack("<II", len(binary), 0x004E4942)
            + binary
        )
        Path(path).write_bytes(
            struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks
        )
