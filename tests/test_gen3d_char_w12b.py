import copy

import pytest
from alture_jarvis.gen3d.char import faceskin


def original():
    return (
        {
            "attributes": {
                "POSITION": 0,
                "TEXCOORD_0": 2,
                "TEXCOORD_1": 3,
                "COLOR_1": 5,
            },
            "indices": 7,
            "material": 0,
        },
        {
            "name": "Material_0",
            "pbrMetallicRoughness": {"baseColorTexture": {"index": 1}},
        },
    )


def test_eye_texture_uses_default_uv_and_keeps_shared_primitive():
    prim, mat = original()
    unchanged = copy.deepcopy((prim, mat))
    patch, skin = faceskin.eye_patch(prim, mat, indices=8, uv=9)
    assert patch["attributes"] == {"POSITION": 0, "TEXCOORD_0": 9, "COLOR_1": 5}
    assert patch["indices"] == 8
    assert skin["name"] == "Skin_eye_uv"
    assert (prim, mat) == unchanged


def test_uv0_rejects_a_second_map_with_native_coordinates():
    prim, mat = original()
    mat["extensions"] = {
        "KHR_materials_clearcoat": {"clearcoatNormalTexture": {"index": 4}}
    }
    with pytest.raises(ValueError, match="UV"):
        faceskin.eye_patch(prim, mat, indices=8, uv=9)


def test_eye_texture_does_not_inherit_native_texture_coordinates_or_transform():
    prim, mat = original()
    previous = mat["pbrMetallicRoughness"]["baseColorTexture"]
    previous.update(
        texCoord=1, extensions={"KHR_texture_transform": {"offset": [0.25, 0.5]}}
    )
    _, skin = faceskin.eye_patch(prim, mat, indices=8, uv=9)
    assert skin["pbrMetallicRoughness"]["baseColorTexture"] == {}
    assert previous["texCoord"] == 1
