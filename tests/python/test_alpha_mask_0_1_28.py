"""Add-on 0.1.28: alpha masks that follow the top's clothes state, and the mask's UV set.

kk2b_20261218_153304 (frame ~6780): a character with a body-tights bra (Shader Forge/main_opaque2,
`_AlphaMaskuv` 1, carrying the top's bra mask) and the top half off (clothes state 1) showed skin through
the grey fabric. The game keeps a texel where min(max(1 - _alpha_a, R), max(1 - _alpha_b, G)) >= 0.5,
with the flags ChaControl.ChangeAlphaMask sets from the top's state on the body, o_bra_a/o_bra_b and
o_inner_a/o_inner_b, and samples the mask with the second UV set when `_AlphaMaskuv` is on. KKBP
applied the dressed rule on the first UV set.
"""

import numpy as np

from kk2blender import item_state


def test_force_visibility_follows_the_top_state():
    # column 0 is the top; the other slots don't matter
    clothes = np.array([[0, 3, 1], [1, 0, 0], [2, 0, 0], [3, 0, 0], [np.nan, 0, 0]], dtype=float)
    assert item_state.force_visibility(clothes, 2).tolist() == [2, 1, 1, 0, 2]
    # a material whose Force visibility isn't KKBP's 2 keeps it while dressed and never goes above it
    assert item_state.force_visibility(clothes, 1).tolist() == [1, 1, 1, 0, 1]
    assert item_state.force_visibility(clothes, 0).tolist() == [0, 0, 0, 0, 0]


def test_force_visibility_matches_the_game_rule_on_kk_masks():
    # KKBP's parser: 2 keeps R white, 1 keeps R or G white, 0 keeps all. The game: min(max(1-a, R),
    # max(1-b, G)). On KK masks (white in G wherever white in R) both agree for every state.
    rng = np.random.default_rng(1)
    r = rng.random(500) > 0.6
    g = r | (rng.random(500) > 0.5)
    for state, (a, b) in enumerate([(1, 1), (0, 1), (0, 1), (0, 0)]):
        game = np.minimum(np.maximum(1 - a, r), np.maximum(1 - b, g)) >= 0.5
        fv = item_state.force_visibility(np.array([[state]], dtype=float), 2)[0]
        kkbp = {2: r, 1: r | g, 0: np.ones_like(r)}[int(fv)]
        assert (game == kkbp).all(), state


def test_top_masked_renderers():
    assert item_state.top_masked("body", ())
    assert item_state.top_masked(None, {"o_bra_b"})
    assert item_state.top_masked(None, {"BodyTop/ct_bra/cf_o_root/bodytights/n_top_b/o_bra_a"})
    assert item_state.top_masked(None, {"o_inner_a"})
    # the bra's lower part, the top itself and other clothes keep their own flags
    assert not item_state.top_masked(None, {"o_body_allbodytights_bot_b"})
    assert not item_state.top_masked(None, {"o_top_kuro_top_a", "ayasailor"})
    assert not item_state.top_masked("hair", ())


def test_alpha_mask_uv_set():
    assert item_state.alpha_mask_uv({"_AlphaMaskuv": 1, "_alpha_a": 1}) == 1
    assert item_state.alpha_mask_uv({"_AlphaMaskuv": 0}) == 0
    assert item_state.alpha_mask_uv({}) == 0
    assert item_state.alpha_mask_uv(None) == 0
    assert item_state.alpha_mask_uv({"_AlphaMaskuv": "x"}) == 0


def test_addon_version():
    # read from the files (importing kkbp_link needs a stand-in bpy, which would leak into later tests)
    import re
    import tomllib
    from pathlib import Path
    pkg = Path(item_state.__file__).parent
    v = tomllib.loads((pkg / "blender_manifest.toml").read_text(encoding="utf-8"))["version"]
    assert tuple(map(int, v.split("."))) >= (0, 1, 28)
    assert re.search(r'^ADDON_VERSION = "%s"$' % re.escape(v), (pkg / "kkbp_link.py").read_text(encoding="utf-8"), re.M)
