"""Experimental Blender alternatives (add-on 0.1.12): the mappings and the spring-bone solver."""

import math

import numpy as np
import pytest

from kk2blender import physics_math as pm


# ---- cloth ---------------------------------------------------------------------------------------

def test_pin_from_max_distance():
    w = pm.unity_pin([0.0, 0.5, 1.0, 3.4028235e38, float("nan"), float("inf"), -0.1])
    np.testing.assert_allclose(w, [1.0, 0.5, 0.0, 0.0, 0.0, 0.0, 1.0])
    np.testing.assert_allclose(pm.unity_pin([0.0, 0.0]), [1.0, 1.0])
    np.testing.assert_allclose(pm.unity_pin([3.4e38, 3.4e38]), [0.0, 0.0])
    assert len(pm.unity_pin([])) == 0


def test_pin_weights_follow_the_unity_vertex():
    # Blender vertices made from Unity vertices 2, 0, 0, 1 (a split seam repeats one) and an unknown one.
    w = pm.pin_weights([0.0, 0.2, 0.4], [2, 0, 0, 1, 7])
    np.testing.assert_allclose(w, [0.0, 1.0, 1.0, 0.5, 0.0])


def test_cloth_settings_map_unity_ranges():
    soft = pm.cloth_settings({"stretching_stiffness": 0.0, "bending_stiffness": 0.0, "damping": 0.0, "friction": 0.0})
    firm = pm.cloth_settings({"stretching_stiffness": 1.0, "bending_stiffness": 1.0, "damping": 1.0, "friction": 1.0,
                              "use_gravity": False})
    assert soft["tension_stiffness"] == 5.0 and firm["tension_stiffness"] == 50.0
    assert math.isclose(soft["bending_stiffness"], 0.05) and math.isclose(firm["bending_stiffness"], 5.0)
    assert soft["air_damping"] == 1.0 and firm["air_damping"] == 10.0
    assert soft["gravity"] == 1.0 and firm["gravity"] == 0.0
    assert firm["friction"] > soft["friction"]
    # Out-of-range values are clamped.
    assert pm.cloth_settings({"stretching_stiffness": 7})["tension_stiffness"] == 50.0


# ---- spring bones --------------------------------------------------------------------------------

def test_from_to_rotations():
    rng = np.random.default_rng(1)
    a = rng.normal(size=(50, 3))
    b = rng.normal(size=(50, 3))
    r = pm.from_to(a, b)
    got = np.einsum("nij,nj->ni", r, a / np.linalg.norm(a, axis=1, keepdims=True))
    np.testing.assert_allclose(got, b / np.linalg.norm(b, axis=1, keepdims=True), atol=1e-9)
    np.testing.assert_allclose(np.linalg.det(r), 1.0, atol=1e-9)
    flip = pm.from_to(np.array([0.0, 1.0, 0.0]), np.array([0.0, -1.0, 0.0]))
    np.testing.assert_allclose(flip @ [0, 1, 0], [0, -1, 0], atol=1e-9)
    np.testing.assert_allclose(pm.from_to(np.zeros(3), np.ones(3)), np.eye(3))


def hair(n=4, **kw):
    """A straight chain hanging along -Y, 0.1 apart, as Studio exports it."""
    ps = [{"transform": "hair", "parent": -1, "init_local_position": [0, 0, 0], "init_local_rotation": [0, 0, 0, 1],
           "child_count": 1}]
    for i in range(1, n):
        ps.append({"transform": f"hair/{i}", "parent": i - 1, "init_local_position": [0, -0.1, 0],
                   "init_local_rotation": [0, 0, 0, 1], "child_count": 1 if i < n - 1 else 0,
                   "damping": kw.get("damping", 0.1), "elasticity": kw.get("elasticity", 0.05),
                   "stiffness": kw.get("stiffness", 0.0), "inert": kw.get("inert", 0.0), "radius": kw.get("radius", 0.02)})
    info = {"type": "DynamicBone", "particles": ps, "gravity": kw.get("gravity", [0, 0, 0]), "force": kw.get("force", [0, 0, 0]),
            "weight": 1.0}
    return pm.chain_from_header(info)


def anchor(frames, positions=None, rotations=None):
    m = np.broadcast_to(np.eye(4), (frames, 4, 4)).copy()
    if positions is not None:
        m[:, :3, 3] = positions
    if rotations is not None:
        m[:, :3, :3] = rotations
    return m


def test_a_chain_at_rest_stays_at_rest():
    ch = hair()
    F = 30
    pos, A = pm.simulate(ch, {0: anchor(F)}, np.zeros((F, 3)))
    np.testing.assert_allclose(pos, np.transpose(A[:, :, :3, 3], (1, 0, 2)), atol=1e-12)
    W = pm.solved_matrices(ch, pos, A)
    np.testing.assert_allclose(W, A, atol=1e-9)


def test_lengths_are_kept_and_the_root_follows_its_anchor():
    ch = hair(force=[0.002, 0, 0])
    F = 60
    path = np.stack([np.sin(np.arange(F) * 0.2) * 0.3, np.zeros(F), np.zeros(F)], axis=1)
    pos, A = pm.simulate(ch, {0: anchor(F, path)}, path)
    np.testing.assert_allclose(pos[:, 0], path, atol=1e-12)
    seg = np.linalg.norm(np.diff(pos, axis=1), axis=2)
    np.testing.assert_allclose(seg, 0.1, atol=1e-9)
    # The force and the swinging root move the tip away from straight below the root.
    assert np.abs(pos[:, -1, 0] - path[:, 0]).max() > 0.01


def test_relative_gravity_pulls_only_when_the_root_turns():
    F = 120
    ch = hair(gravity=[0, -0.01, 0], elasticity=0.05)
    still, _ = pm.simulate(ch, {0: anchor(F)}, np.zeros((F, 3)))
    np.testing.assert_allclose(still[:, -1], [[0, -0.3, 0]] * F, atol=1e-9)  # rest pose already holds gravity
    # From frame 10 the root is turned nearly upside down: elasticity pulls the chain toward its turned
    # rest (up), and gravity, which now acts, holds it lower than it would be without gravity.
    a = math.radians(170)
    turn = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
    rot = np.broadcast_to(np.eye(3), (F, 3, 3)).copy()
    rot[10:] = turn
    with_g, _ = pm.simulate(ch, {0: anchor(F, rotations=rot)}, np.zeros((F, 3)))
    without, _ = pm.simulate(hair(elasticity=0.05), {0: anchor(F, rotations=rot)}, np.zeros((F, 3)))
    assert without[-1, -1, 1] > 0.2  # swung up toward the turned rest
    assert with_g[-1, -1, 1] < without[-1, -1, 1] - 0.02
    # Turned that way from the start, that is its rest (gravity was set up there): it doesn't move.
    always, _ = pm.simulate(ch, {0: anchor(F, rotations=np.broadcast_to(turn, (F, 3, 3)))}, np.zeros((F, 3)))
    np.testing.assert_allclose(always[-1, -1], turn @ [0, -0.3, 0], atol=1e-9)


def test_stiffness_one_holds_the_animated_pose():
    ch = hair(stiffness=1.0, gravity=[0, -0.05, 0], force=[0.05, 0, 0])
    F = 20
    pos, A = pm.simulate(ch, {0: anchor(F)}, np.zeros((F, 3)))
    np.testing.assert_allclose(pos, np.transpose(A[:, :, :3, 3], (1, 0, 2)), atol=1e-9)


def test_inertia_one_moves_with_the_object():
    ch = hair(inert=1.0, damping=0.0, elasticity=0.0)
    F = 40
    path = np.stack([np.arange(F) * 0.05, np.zeros(F), np.zeros(F)], axis=1)
    pos, A = pm.simulate(ch, {0: anchor(F, path)}, path)
    np.testing.assert_allclose(pos, np.transpose(A[:, :, :3, 3], (1, 0, 2)), atol=1e-9)
    # Without inertia the chain lags behind the moving root.
    lazy = hair(inert=0.0, damping=0.0, elasticity=0.0)
    pos2, _ = pm.simulate(lazy, {0: anchor(F, path)}, path)
    assert (pos2[-1, -1, 0] - path[-1, 0]) < -0.01


def test_colliders_push_particles_out():
    ch = hair(radius=0.01)
    F = 5
    # A sphere of radius 0.05 sitting on the second particle's rest place, slightly to the side.
    c = pm.Collider(a=np.tile([0.02, -0.1, 0.0], (F, 1)), b=np.tile([0.02, -0.1, 0.0], (F, 1)), radius=np.full(F, 0.05))
    pos, _ = pm.simulate(ch, {0: anchor(F)}, np.zeros((F, 3)), [c])
    d = np.linalg.norm(pos[1:, 1] - [0.02, -0.1, 0.0], axis=1)
    assert (d >= 0.06 - 1e-6).all() or np.allclose(np.linalg.norm(pos[1:, 1] - pos[1:, 0], axis=1), 0.1)
    assert np.abs(pos[1:, 1, 0]).max() > 1e-4  # pushed sideways
    # A capsule along X through the chain pushes the same way.
    cap = pm.Collider(a=np.tile([-0.2, -0.2, 0.01], (F, 1)), b=np.tile([0.2, -0.2, 0.01], (F, 1)), radius=np.full(F, 0.03))
    pos2, _ = pm.simulate(ch, {0: anchor(F)}, np.zeros((F, 3)), [cap])
    assert np.abs(pos2[1:, 2, 2]).max() > 1e-3


def test_solved_matrices_turn_parents_toward_children():
    ch = hair(n=3)
    F = 2
    A = pm.animated(ch, {0: anchor(F)})
    pos = np.transpose(A[:, :, :3, 3], (1, 0, 2)).copy()
    pos[:, 1] = [0.1, 0.0, 0.0]  # the first child swung up to the side (length kept)
    pos[:, 2] = [0.2, 0.0, 0.0]
    W = pm.solved_matrices(ch, pos, A)
    # The root now points its -Y rest direction along +X.
    np.testing.assert_allclose(W[0, 0, :3, :3] @ [0, -1, 0], [1, 0, 0], atol=1e-9)
    np.testing.assert_allclose(W[1, 0, :3, 3], [0.1, 0, 0], atol=1e-12)
    np.testing.assert_allclose(W[2, 0, :3, 3], [0.2, 0, 0], atol=1e-12)


def test_end_particles_and_ver02():
    info = {"type": "DynamicBone_Ver02", "gravity": [0, -0.001, 0], "particles": [
        {"transform": "skirt", "parent": -1, "child_count": 1},
        {"transform": "skirt/a", "parent": 0, "init_local_position": [0, -0.1, 0], "init_local_rotation": [0, 0, 0, 1],
         "child_count": 0, "damping": 0.2, "elasticity": 0.1},
        {"transform": None, "parent": 1, "end_offset": [0, -0.05, 0]},
    ]}
    ch = pm.chain_from_header(info)
    assert not ch.relative_gravity
    assert list(ch.has_transform) == [True, True, False]
    np.testing.assert_allclose(ch.local[2, :3, 3], [0, -0.05, 0])
    pos, A = pm.simulate(ch, {0: anchor(10)}, np.zeros((10, 3)))
    assert pos[-1, 2, 1] < -0.15  # absolute gravity pulls (a little) even at rest
    with pytest.raises(ValueError):
        pm.simulate(pm.chain_from_header({"particles": [{"transform": "a", "parent": 1}, {"transform": "b", "parent": -1}]}),
                    {1: anchor(2)}, np.zeros((2, 3)))


# ---- particles, fog, modifier order ---------------------------------------------------------------

def test_particle_settings():
    info = {"loop": True, "max_particles": 1000,
            "start_lifetime": {"mode": "constant", "value": 2.0},
            "start_speed": {"mode": "twoconstants", "min": 1.0, "max": 3.0},
            "start_size": {"mode": "twoconstants", "min": 0.1, "max": 0.3},
            "gravity_modifier": {"mode": "constant", "value": 0.5},
            "start_color": {"mode": "color", "color": [1, 0.5, 0.25, 1]},
            "emission": {"enabled": True, "rate_over_time": {"mode": "constant", "value": 10.0},
                         "bursts": [{"min": 4, "max": 6, "cycles": 2}]},
            "shape": {"enabled": True, "type": "sphere", "radius": 0.5},
            "color_over_lifetime": {"mode": "gradient", "gradient": {"colors": [[0, 1, 1, 1], [1, 0, 0, 0]],
                                                                      "alphas": [[0, 1], [0.5, 0.5], [1, 0]]}},
            "renderer": {"blend": "add"}}
    emitting = np.zeros(120, dtype=bool)
    emitting[30:90] = True  # 2 s at 30 fps
    s = pm.particle_settings(info, 30.0, emitting, frame_start=1)
    assert s["count"] == 20 + 10
    assert (s["frame_start"], s["frame_end"]) == (31, 90)
    assert s["lifetime"] == 60.0
    assert s["normal_factor"] == 2.0
    assert math.isclose(s["particle_size"], 0.2) and math.isclose(s["size_random"], 2 / 3)
    assert s["gravity"] == 0.5 and s["emit_from"] == "VOLUME" and s["additive"]
    assert s["color"] == (1.0, 0.5, 0.25, 1.0)
    stops = s["color_over_life"]
    assert [t[0] for t in stops] == [0.0, 0.5, 1.0]
    np.testing.assert_allclose(stops[1], [0.5, 0.5, 0.5, 0.5, 0.5])
    # Never emitting: nothing to make.
    assert pm.particle_settings(info, 30.0, np.zeros(10, bool))["count"] == 0
    assert s["drawn"] and s["render_mode"] == "billboard"
    off = dict(info, renderer={"enabled": False, "render_mode": "stretch", "blend": "add"})
    t = pm.particle_settings(off, 30.0, emitting)
    assert not t["drawn"] and t["render_mode"] == "stretch" and t["count"] == s["count"]


def test_fog_volume():
    f = pm.fog_volume([0.5, 0.6, 0.7, 1.0], start=10.0, height=-3)
    assert f["color"] == (0.5, 0.6, 0.7)
    assert math.isclose(f["density"], 1 / 40)
    assert f["height"] == 1.0


def test_subdivision_goes_after_deformers_before_outlines():
    assert pm.subdivision_index([]) == 0
    assert pm.subdivision_index(["ARMATURE"]) == 1
    assert pm.subdivision_index(["ARMATURE", "SOLIDIFY"]) == 1
    assert pm.subdivision_index(["ARMATURE", "MESH_CACHE", "CLOTH", "SOLIDIFY", "NODES"]) == 3
    assert pm.subdivision_index(["SOLIDIFY", "NODES"]) == 0
    assert pm.subdivision_index(["NODES"]) == 1
