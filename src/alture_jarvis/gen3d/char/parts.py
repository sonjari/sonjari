# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Color prototypes sampled from a head cutout. Requires a crown and visible cheeks."""
import numpy as np

RULES = {"crown_height": .24, "cheek_x": (.29, .71), "cheek_y": (.46, .72),
         "clusters": 5, "max_distance": 54., "hair_seed_separation": 17.}


def _clusters(samples):
    if not len(samples):
        return np.empty((0, 3))
    # Quantized modes seed weighted Lloyd iterations without relying on a hair hue.
    bins, counts = np.unique(samples.astype(int)//12, axis=0, return_counts=True)
    colors = bins.astype(float)*12+5.5
    centers = [colors[counts.argmax()]]
    for _ in range(1, min(len(bins), RULES["clusters"])):
        d = np.min([np.square(colors-c).sum(1) for c in centers], axis=0)
        centers.append(colors[np.argmax(d*counts)])
    centers = np.array(centers)
    for _ in range(8):
        labels = np.argmin([np.square(colors-c).sum(1) for c in centers], axis=0)
        updated = centers.copy()
        for i in range(len(centers)):
            group = labels == i
            if group.any():
                updated[i] = np.average(colors[group], axis=0, weights=counts[group])
        if np.allclose(updated, centers):
            break
        centers = updated
    return centers


def _distance(rgb, centers):
    best = np.full(rgb.shape[:-1], np.inf, dtype=np.float32)
    for center in centers:
        best = np.minimum(best, np.square(rgb-center.astype(np.float32)).sum(-1))
    return np.sqrt(best)


def masks(image):
    rgba = np.asarray(image.convert("RGBA"))
    rgb = rgba[..., :3].astype(np.float32)
    fg = rgba[..., 3] > 127
    y, x = np.nonzero(fg)
    if not len(x):
        return {part: fg.copy() for part in ("skin", "hair", "other")}
    xmin, xmax, ymin, ymax = x.min(), x.max(), y.min(), y.max()
    yy, xx = np.ogrid[:fg.shape[0], :fg.shape[1]]
    u, v = (xx-xmin)/max(1,xmax-xmin), (yy-ymin)/max(1,ymax-ymin)
    crown = fg & (v<RULES["crown_height"])
    hair_distance = _distance(rgb, _clusters(rgb[crown]))
    x0, x1 = RULES["cheek_x"]
    y0, y1 = RULES["cheek_y"]
    cheeks = fg & (u>=x0) & (u<=x1) & (v>=y0) & (v<=y1)
    # Shaded cheeks can be blue. Use their location and distance from crown colors.
    skin_seeds = cheeks & (hair_distance>RULES["hair_seed_separation"])
    skin_distance = _distance(rgb, _clusters(rgb[skin_seeds]))
    skin = fg & (skin_distance<hair_distance) & (skin_distance<=RULES["max_distance"])
    hair = fg & ~skin & (hair_distance<=RULES["max_distance"])
    return {"skin": skin, "hair": hair, "other": fg & ~(skin|hair)}
