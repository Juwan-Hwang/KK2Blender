"""0.1.14: accessories worn twice in the same place, each cut out to its own patch, are lifted apart so
EEVEE's depth-equal shading doesn't paint one copy's clipped pixels over the other's patch."""

import numpy as np

from kk2blender import coplanar


def cape(seed=0, n=50):
    return np.random.default_rng(seed).random((n, 3))


def test_identical_copies_group_and_others_dont():
    a = cape()
    groups = coplanar.coincident_groups({
        "tex03_2": a.copy(), "tex03": a + 1e-7, "other": cape(1), "small": cape(0, 10),
    })
    assert groups == [["tex03", "tex03_2"]]


def test_a_moved_copy_is_not_coincident():
    a = cape()
    assert coplanar.coincident_groups({"a": a, "b": a + [0.0, 0.0, 0.001]}) == []
    # one vertex off is enough: a shape-edited copy is its own surface
    b = a.copy()
    b[7, 2] += 0.001
    assert coplanar.coincident_groups({"a": a, "b": b}) == []


def test_three_copies_and_two_groups():
    a, b = cape(2), cape(3)
    groups = coplanar.coincident_groups({"c": a, "a": a, "b": a, "y": b, "x": b, "z": cape(4)})
    assert groups == [["a", "b", "c"], ["x", "y"]]


def test_lifts_keep_the_first_and_step_the_rest():
    got = coplanar.lifts([["a", "b", "c"], ["x", "y"]])
    assert set(got) == {"b", "c", "y"}
    assert got["b"] == coplanar.STEP and got["y"] == coplanar.STEP
    assert abs(got["c"] - 2 * coplanar.STEP) < 1e-12
    # far below anything visible, inside KKBP's 0.5 mm outline shell
    assert 2 * coplanar.STEP < 0.0005


def test_empty_meshes_are_ignored():
    assert coplanar.coincident_groups({"a": np.zeros((0, 3)), "b": np.zeros((0, 3))}) == []
