# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0 OR PolyForm-Small-Business-1.0.0 (see LICENSE.md next to the gen3d / genvideo pack)
"""Comparison sheet with the same source paths and values in its JSON receipt."""
import math
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from ..preview import _font
from .ledger import inside, write_json


def render(root, cells, slot):
    if not isinstance(cells, list) or not 1 <= len(cells) <= 64:
        raise ValueError("고르는 칸은 1~64개")
    rows = []
    for cell in cells:
        title = str(cell["title"])
        name = cell.get("image")
        path = inside(root, name) if name else None
        numbers = cell.get("numbers", {})
        if not isinstance(numbers, dict) or not all(isinstance(v, (float, int)) and math.isfinite(v)
                                                    for v in numbers.values()):
            raise ValueError("칸의 숫자 오류")
        rows.append({"title": title, "image": name, "numbers": numbers,
                     "present": bool(path and path.is_file())})
    width, photo = 300, 240
    captions = [textwrap.wrap(r["title"], 17) + [line for k,v in r["numbers"].items()
                for line in textwrap.wrap(f"{k}  {v}", 22)] for r in rows]
    height = photo + max(map(len, captions))*22 + 20
    cols = min(4, len(rows))
    canvas = Image.new("RGB", (cols*width, math.ceil(len(rows)/cols)*height), "#eeeeea")
    draw = ImageDraw.Draw(canvas)
    font = _font(16)
    for i, row in enumerate(rows):
        x, y = (i%cols)*width, (i//cols)*height
        if row["present"]:
            with Image.open(inside(root, row["image"])) as im:
                tile = ImageOps.contain(im.convert("RGBA"), (width-12, photo-12))
            canvas.paste(tile, (x+(width-tile.width)//2, y+(photo-tile.height)//2), tile)
        else:
            draw.text((x+width//2,y+photo//2), "없음", anchor="mm", fill="#555555", font=font)
        for j, line in enumerate(captions[i]):
            draw.text((x+8,y+photo+22*j), line, fill="#242424", font=font)
    png, receipt = Path(slot)/"sheet.png", Path(slot)/"sheet.json"
    canvas.save(png)
    write_json(receipt, {"cells": rows})
    return {"image": str(png), "json": str(receipt)}
