"""Add-on 0.1.29: the stacked spring-bone solver (equal to the per-chain one), and the skin follow that
lets a prop's dynamic bones move its baked vertices (the export has no skin weights for props)."""

import numpy as np

from kk2blender import physics_math as pm

from test_physics_0_1_12 import anchor, hair


def _rot_x(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def _case(rng, n, frames, gravity, inert, colliders, weight=1.0):
    ch = hair(n, damping=rng.uniform(0.05, 0.3), elasticity=rng.uniform(0.01, 0.2), stiffness=rng.uniform(0, 0.5),
              inert=inert, radius=0.02, gravity=gravity)
    ch.weight = weight
    t = np.linspace(0, 2 * np.pi, frames)
    pos = np.stack([0.3 * np.sin(t * rng.uniform(1, 3)), 0.1 * np.cos(t), 0.05 * t], axis=1)
    rots = np.stack([_rot_x(0.6 * np.sin(t[i] * 2)) for i in range(frames)])
    cols = []
    if colliders:
        cols.append(pm.Collider(a=np.tile([0.02, -0.15, 0.0], (frames, 1)), b=np.tile([0.02, -0.25, 0.01], (frames, 1)),
                                radius=np.full(frames, 0.04)))
    return ch, {0: anchor(frames, pos, rots)}, pos + 0.01, cols


def test_batch_equals_per_chain():
    rng = np.random.default_rng(7)
    F = 40
    items = [_case(rng, 3, F, [0, -0.002, 0], 0.0, False),
             _case(rng, 6, F, [0, 0, 0], 0.5, True),
             _case(rng, 4, F, [0, -0.001, 0.0005], 1.0, True, weight=0.6),
             _case(rng, 2, F, [0, 0, 0], 0.2, False)]
    batch = pm.simulate_batch(items)
    for it, (pos_b, A_b) in zip(items, batch):
        pos, A = pm.simulate(*it)
        assert np.allclose(pos, pos_b, atol=1e-12)
        assert np.allclose(A, A_b)


def test_batch_groups_long_clips(monkeypatch):
    rng = np.random.default_rng(3)
    items = [_case(rng, 4, 25, [0, -0.002, 0], 0.3, i % 2 == 0) for i in range(5)]
    monkeypatch.setattr(pm, "BATCH_FLOATS", 4 * 25 * 16 * 2)  # two chains per group
    batch = pm.simulate_batch(items)
    for it, (pos_b, _) in zip(items, batch):
        assert np.allclose(pm.simulate(*it)[0], pos_b, atol=1e-12)


def _skinned_strip(frames=30):
    """A strip of vertices along -Y carried by two bones: top half by bone 1, bottom half by bone 2
    (a child that swings), with a blended vertex in the middle."""
    N = 9
    y = -np.linspace(0, 0.4, N)
    X0 = np.stack([np.full(N, 0.01), y, np.full(N, 0.02)], axis=1)
    t = np.linspace(0, 1, frames)
    b1 = np.broadcast_to(np.eye(4), (frames, 4, 4)).copy()
    b1[:, :3, 3] = np.stack([0.1 * t, np.zeros(frames), np.zeros(frames)], axis=1)
    b2 = b1.copy()
    for f in range(frames):
        r = np.eye(4)
        r[:3, :3] = _rot_x(0.8 * np.sin(3 * t[f]))
        r[:3, 3] = [0, -0.2, 0]
        b2[f] = b1[f] @ r
    w1 = np.clip((y + 0.25) / 0.1, 0, 1)  # 1 at the top, 0 at the bottom, a blend around y=-0.2
    X = np.zeros((frames, N, 3))
    inv1, inv2 = np.linalg.inv(b1[0]), np.linalg.inv(b2[0])
    x0 = np.concatenate([X0, np.ones((N, 1))], axis=1)
    for f in range(frames):
        p1 = (b1[f] @ inv1 @ x0.T).T[:, :3]
        p2 = (b2[f] @ inv2 @ x0.T).T[:, :3]
        X[f] = w1[:, None] * p1 + (1 - w1[:, None]) * p2
    return X, b1, b2, w1


def test_fit_two_bone_learns_the_skin():
    X, b1, b2, w1 = _skinned_strip()
    samples = np.arange(0, 30, 3)
    G = np.stack([np.broadcast_to(np.eye(4), (len(samples), 4, 4)), pm.bone_motion(b1, samples),
                  pm.bone_motion(b2, samples)])
    bones, w = pm.fit_two_bone(X[samples], G)
    # Weight on bone 1 for each vertex, whichever slot it sits in.
    on1 = np.where(bones[:, 0] == 1, w, 0.0) + np.where(bones[:, 1] == 1, 1 - w, 0.0)
    assert np.allclose(on1, w1, atol=1e-6)


def test_follow_bones_reproduces_a_new_pose():
    X, b1, b2, w1 = _skinned_strip()
    samples = np.arange(0, 30, 3)
    G = np.stack([np.broadcast_to(np.eye(4), (len(samples), 4, 4)), pm.bone_motion(b1, samples),
                  pm.bone_motion(b2, samples)])
    bones, w = pm.fit_two_bone(X[samples], G)
    # A "simulated" bone 2 that swings the other way; the skin must follow it exactly (linear blend).
    sim2 = b2.copy()
    for f in range(len(sim2)):
        r = np.eye(4)
        r[:3, :3] = _rot_x(-0.5 * f / 30)
        sim2[f] = b2[f] @ r
    D = {2: (sim2 - b2) @ np.linalg.inv(b2[samples[0]])}
    moved = pm.follow_bones(X, X[samples[0]], D, bones, w)
    N = X.shape[1]
    x0 = np.concatenate([X[0], np.ones((N, 1))], axis=1)
    for f in (0, 10, 29):
        p1 = (b1[f] @ np.linalg.inv(b1[0]) @ x0.T).T[:, :3]
        p2 = (sim2[f] @ np.linalg.inv(b2[0]) @ x0.T).T[:, :3]
        want = w1[:, None] * p1 + (1 - w1[:, None]) * p2
        assert np.allclose(moved[f], want, atol=1e-6)
    # No corrections: the recording is untouched.
    assert np.allclose(pm.follow_bones(X, X[0], {}, bones, w), X)


def test_fit_prefers_the_nearer_bone_when_motion_cannot_tell():
    N = 4
    X = np.zeros((5, N, 3))
    X[:] = np.array([[0, 0, 0], [0, -0.1, 0], [0, -0.3, 0], [0, -0.4, 0]])
    G = np.broadcast_to(np.eye(4), (3, 5, 4, 4)).copy()  # nothing moved in the recording
    dist = np.array([[1.0] * N, [0.0, 0.1, 0.3, 0.4], [0.4, 0.3, 0.1, 0.0]])
    bones, w = pm.fit_two_bone(X, G, dist)
    assert list(bones[:, 0]) == [1, 1, 2, 2]
    assert np.allclose(w, 1.0)
