"""The math of the experimental Blender alternatives to the game's physics and effects. Pure numpy,
so it is tested outside Blender.

- Unity Cloth -> Blender Cloth: a pin weight per vertex from Unity's max distance, and Cloth settings
  from Unity's stiffness, damping and friction.
- Dynamic bones -> a spring-bone solver that follows what DynamicBone does each frame (Verlet step with
  damping and inertia, elasticity and stiffness toward the animated pose, colliders, fixed length),
  working in the game's world space from the bake's recorded root motion.
- Particle systems -> Blender particle settings.
- Studio fog -> a volume's colour and density.

Every mapping is an approximation: Blender's solvers are not Unity's. The recorded game result stays
the default everywhere; these only feed the optional modes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

FREE_DISTANCE = 1e30  # Unity's float.MaxValue max distance means "unconstrained"


# ---- Unity Cloth --------------------------------------------------------------------------------

def unity_pin(max_distance) -> np.ndarray:
    """Per Unity cloth vertex: 1 = fully pinned (max distance 0), 0 = free (the largest finite max
    distance, or unconstrained), linear in between."""
    d = np.asarray(max_distance, dtype=np.float64).copy()
    d[~np.isfinite(d)] = np.inf
    free = d >= FREE_DISTANCE
    finite = ~free
    d = np.maximum(d, 0.0)
    w = np.zeros(len(d))
    if finite.any():
        top = float(d[finite].max())
        if top <= 0.0:
            w[finite] = 1.0
        else:
            w[finite] = 1.0 - np.clip(d[finite] / top, 0.0, 1.0)
    return w


def pin_weights(max_distance, vertex_index) -> np.ndarray:
    """Pin weight of each Blender vertex, from the Unity vertex it was made from (_KK_VERTEX)."""
    w = unity_pin(max_distance)
    idx = np.asarray(vertex_index, dtype=np.int64)
    out = np.zeros(len(idx))
    ok = (idx >= 0) & (idx < len(w))
    out[ok] = w[idx[ok]]
    return out


def cloth_settings(params: dict) -> dict:
    """Blender Cloth settings (names as on ClothSettings / collision settings) from Unity's cloth.
    Unity's stiffnesses and damping are 0..1; Blender's are open ranges, so they map onto ranges that
    look alike for KK's skirts: stiffness 1 is a firm fabric (tension 50), 0 a loose one (5)."""
    stretch = float(np.clip(params.get("stretching_stiffness", 1.0), 0.0, 1.0))
    bend = float(np.clip(params.get("bending_stiffness", 1.0), 0.0, 1.0))
    damping = float(np.clip(params.get("damping", 0.0), 0.0, 1.0))
    friction = float(np.clip(params.get("friction", 0.5), 0.0, 1.0))
    tension = 5.0 + 45.0 * stretch
    return {
        "quality": 8,
        "mass": 0.3,
        "tension_stiffness": tension,
        "compression_stiffness": tension,
        "shear_stiffness": tension * 0.5,
        "bending_stiffness": float(0.05 * (100.0 ** bend)),
        "tension_damping": 5.0 + 20.0 * damping,
        "compression_damping": 5.0 + 20.0 * damping,
        "shear_damping": 5.0 + 20.0 * damping,
        "air_damping": 1.0 + 9.0 * damping,
        "pin_stiffness": 1.0,
        "gravity": 1.0 if params.get("use_gravity", True) else 0.0,
        "friction": 2.0 + 18.0 * friction,
        "collision_quality": 4,
        "distance_min": 0.004,
    }


# ---- Dynamic bones ------------------------------------------------------------------------------

def quat_matrix(q) -> np.ndarray:
    """3x3 rotation from a quaternion (x, y, z, w), Unity's order."""
    x, y, z, w = [float(v) for v in q]
    n = x * x + y * y + z * z + w * w
    if n < 1e-12:
        return np.eye(3)
    s = 2.0 / n
    return np.array([
        [1 - s * (y * y + z * z), s * (x * y - z * w), s * (x * z + y * w)],
        [s * (x * y + z * w), 1 - s * (x * x + z * z), s * (y * z - x * w)],
        [s * (x * z - y * w), s * (y * z + x * w), 1 - s * (x * x + y * y)],
    ])


def from_to(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """(..., 3, 3) rotations taking directions a to b (shortest arc); identity where either is zero."""
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    na = np.linalg.norm(a, axis=-1, keepdims=True)
    nb = np.linalg.norm(b, axis=-1, keepdims=True)
    ok = (na[..., 0] > 1e-12) & (nb[..., 0] > 1e-12)
    a = np.where(na > 1e-12, a / np.maximum(na, 1e-12), 0.0)
    b = np.where(nb > 1e-12, b / np.maximum(nb, 1e-12), 0.0)
    v = np.cross(a, b)
    c = np.sum(a * b, axis=-1)
    shape = a.shape[:-1]
    out = np.broadcast_to(np.eye(3), shape + (3, 3)).copy()
    k = np.zeros(shape + (3, 3))
    k[..., 0, 1], k[..., 0, 2] = -v[..., 2], v[..., 1]
    k[..., 1, 0], k[..., 1, 2] = v[..., 2], -v[..., 0]
    k[..., 2, 0], k[..., 2, 1] = -v[..., 1], v[..., 0]
    general = ok & (c > -1.0 + 1e-9)
    factor = np.where(general, 1.0 / np.maximum(1.0 + c, 1e-12), 0.0)
    out = out + np.where(general[..., None, None], k + (k @ k) * factor[..., None, None], 0.0)
    # Opposite directions: half a turn about any axis perpendicular to a.
    flip = ok & ~general
    if np.any(flip):
        af = a[flip]
        axis = np.cross(af, np.array([1.0, 0.0, 0.0]))
        small = np.linalg.norm(axis, axis=-1) < 1e-6
        axis[small] = np.cross(af[small], np.array([0.0, 1.0, 0.0]))
        axis /= np.linalg.norm(axis, axis=-1, keepdims=True)
        out[flip] = 2.0 * axis[:, :, None] * axis[:, None, :] - np.eye(3)
    return out


@dataclass
class Collider:
    """A DynamicBoneCollider, already placed per frame in world space: centre a (F, 3), end b (F, 3)
    (b == a for a sphere), radius (F,), and whether particles are kept outside or inside it."""

    a: np.ndarray
    b: np.ndarray
    radius: np.ndarray
    inside: bool = False


@dataclass
class Chain:
    """One dynamic bone component, as exported (header "dynamic_bones") and resolved to arrays."""

    parent: np.ndarray            # (P,) parent particle index, -1 for an anchored root
    damping: np.ndarray           # (P,)
    elasticity: np.ndarray
    stiffness: np.ndarray
    inert: np.ndarray
    radius: np.ndarray
    local: np.ndarray             # (P, 4, 4) rest transform relative to the parent (identity for roots)
    has_transform: np.ndarray     # (P,) bool: False for a virtual end particle
    child_count: np.ndarray       # (P,) children of the particle's transform in the hierarchy
    gravity: np.ndarray = field(default_factory=lambda: np.zeros(3))
    force: np.ndarray = field(default_factory=lambda: np.zeros(3))
    weight: float = 1.0
    relative_gravity: bool = True  # DynamicBone: gravity acts only as the root turns away from its rest


def local_matrix(position, rotation, scale=(1.0, 1.0, 1.0)) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = quat_matrix(rotation) * np.asarray(scale, dtype=np.float64)[None, :]
    m[:3, 3] = position
    return m


def chain_from_header(info: dict) -> Chain:
    """A Chain from one "dynbone:..." header entry (Studio 0.1.10's PhysicsCapture)."""
    ps = info.get("particles") or []
    n = len(ps)
    local = np.broadcast_to(np.eye(4), (n, 4, 4)).copy()
    has_t = np.zeros(n, dtype=bool)
    for i, p in enumerate(ps):
        has_t[i] = p.get("transform") is not None
        if int(p.get("parent", -1)) < 0:
            continue
        if has_t[i]:
            local[i] = local_matrix(p.get("init_local_position") or (0, 0, 0),
                                    p.get("init_local_rotation") or (0, 0, 0, 1),
                                    p.get("init_local_scale") or (1, 1, 1))
        else:
            local[i, :3, 3] = p.get("end_offset") or (0, 0, 0)

    def col(name, default):
        return np.array([float(p.get(name, default) if p.get(name) is not None else default) for p in ps])

    return Chain(
        parent=np.array([int(p.get("parent", -1)) for p in ps], dtype=np.int64),
        damping=np.clip(col("damping", 0.1), 0.0, 1.0),
        elasticity=np.clip(col("elasticity", 0.1), 0.0, 1.0),
        stiffness=np.clip(col("stiffness", 0.0), 0.0, 1.0),
        inert=np.clip(col("inert", 0.0), 0.0, 1.0),
        radius=np.maximum(col("radius", 0.0), 0.0),
        local=local,
        has_transform=has_t,
        child_count=np.array([int(p.get("child_count", 1) if p.get("child_count") is not None else 1) for p in ps]),
        gravity=np.asarray(info.get("gravity") or (0, 0, 0), dtype=np.float64),
        force=np.asarray(info.get("force") or (0, 0, 0), dtype=np.float64),
        weight=float(info.get("weight", 1.0) if info.get("weight") is not None else 1.0),
        relative_gravity=info.get("type", "DynamicBone") != "DynamicBone_Ver02",
    )


def _depths(parent: np.ndarray) -> np.ndarray:
    d = np.zeros(len(parent), dtype=np.int64)
    for i, p in enumerate(parent):
        if p >= 0:
            if p >= i:
                raise ValueError("particles must come after their parents")
            d[i] = d[p] + 1
    return d


def animated(chain: Chain, anchors: dict[int, np.ndarray]) -> np.ndarray:
    """(P, F, 4, 4): every particle's animated (not simulated) world matrix: a root follows its anchor
    (the bake's recorded matrix of its transform), a child its parent times its rest transform."""
    frames = next(iter(anchors.values())).shape[0]
    out = np.zeros((len(chain.parent), frames, 4, 4))
    for i, p in enumerate(chain.parent):
        out[i] = anchors[i] if p < 0 else out[p] @ chain.local[i]
    return out


def _collide(pos, radius, colliders: list[Collider], t: int):
    for c in colliders:
        a, b, r = c.a[t], c.b[t], float(c.radius[t])
        ab = b - a
        denom = float(ab @ ab)
        if denom > 1e-12:
            s = np.clip(((pos - a) @ ab) / denom, 0.0, 1.0)
            near = a + s[:, None] * ab
        else:
            near = np.broadcast_to(a, pos.shape)
        d = pos - near
        dist = np.linalg.norm(d, axis=1)
        if c.inside:
            limit = np.maximum(r - radius, 0.0)
            push = dist > limit
        else:
            limit = r + radius
            push = (dist < limit) & (dist > 1e-9)
        if np.any(push):
            pos[push] = near[push] + d[push] / np.maximum(dist[push, None], 1e-12) * limit[push, None]
    return pos


def simulate(chain: Chain, anchors: dict[int, np.ndarray], object_position: np.ndarray,
             colliders: list[Collider] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Runs the chain over every frame. anchors: {root particle: (F, 4, 4) world matrices};
    object_position: (F, 3) world position of the component's transform (its motion is what inertia
    follows). Returns (positions (F, P, 3), animated matrices (P, F, 4, 4))."""
    colliders = colliders or []
    A = animated(chain, anchors)
    P, F = A.shape[0], A.shape[1]
    depth = _depths(chain.parent)
    levels = [np.where(depth == d)[0] for d in range(1, int(depth.max()) + 1)] if P else []
    child = chain.parent >= 0
    scale = np.linalg.norm(A[:, :, :3, 0], axis=-1)  # (P, F) the transform's scale, for radii
    pos = A[:, 0, :3, 3].copy()
    prev = pos.copy()
    out = np.zeros((F, P, 3))
    out[0] = pos
    # DynamicBone's relative gravity: the rest gravity seen from the root's rest orientation.
    root0 = np.where(chain.parent < 0)[0]
    local_gravity = None
    g = chain.gravity
    gn = np.linalg.norm(g)
    if chain.relative_gravity and gn > 0 and len(root0):
        local_gravity = np.linalg.inv(A[root0[0], 0, :3, :3]) @ g
    for t in range(1, F):
        force = g.copy()
        if local_gravity is not None:
            fdir = g / gn
            rf = A[root0[0], t, :3, :3] @ local_gravity
            force = g - fdir * max(float(rf @ fdir), 0.0)
        force = force + chain.force
        move = object_position[t] - object_position[t - 1]
        # Step 1: Verlet with damping; inertia carries the object's own motion over.
        v = pos - prev
        rmove = move[None, :] * chain.inert[:, None]
        new_prev = np.where(child[:, None], pos + rmove, pos)
        stepped = pos + v * (1.0 - chain.damping[:, None]) + force[None, :] + rmove
        pos = np.where(child[:, None], stepped, A[:, t, :3, 3])
        prev = np.where(child[:, None], new_prev, pos)
        # Step 2, parents first: toward the animated pose, colliders, fixed length.
        for idx in levels:
            p0 = chain.parent[idx]
            rest_len = np.linalg.norm(A[p0, t, :3, 3] - A[idx, t, :3, 3], axis=1)
            target = np.einsum("pij,pj->pi", A[p0, t, :3, :3], chain.local[idx, :3, 3]) + pos[p0]
            q = pos[idx]
            q = q + (target - q) * chain.elasticity[idx, None]
            stiff = chain.stiffness[idx]
            d = target - q
            dl = np.linalg.norm(d, axis=1)
            maxlen = rest_len * (1.0 - stiff) * 2.0
            over = (stiff > 0) & (dl > maxlen) & (dl > 1e-12)
            q[over] += d[over] * ((dl[over] - maxlen[over]) / dl[over])[:, None]
            q = _collide(q, chain.radius[idx] * scale[idx, t], colliders, t)
            dd = pos[p0] - q
            ln = np.linalg.norm(dd, axis=1)
            ok = ln > 1e-12
            q[ok] += dd[ok] * ((ln[ok] - rest_len[ok]) / ln[ok])[:, None]
            pos[idx] = q
        out[t] = pos
    if chain.weight < 1.0:
        anim = np.transpose(A[:, :, :3, 3], (1, 0, 2))
        out = anim + (out - anim) * chain.weight
    return out, A


BATCH_FLOATS = 24_000_000  # (particles x frames x 16) per simulate_batch group: ~190 MB of animated matrices


def simulate_batch(items: list) -> list:
    """simulate() for many chains at once: items are (chain, anchors, object_position, colliders), the
    result one (positions, animated matrices) per item, equal to simulate() on each (the chains are
    independent; their particles are stacked so each frame's step runs once for all of them instead
    of once per chain, which made a character's ~30-80 chains a Python loop of chains x frames x
    depth). Long clips are split into groups that keep the stacked matrices under BATCH_FLOATS."""
    out = [None] * len(items)
    group, size = [], 0
    for i, it in enumerate(items):
        p = len(it[0].parent)
        frames = next(iter(it[1].values())).shape[0] if it[1] else 0
        cost = p * frames * 16
        if group and size + cost > BATCH_FLOATS:
            for j, r in zip(group, _simulate_stacked([items[j] for j in group])):
                out[j] = r
            group, size = [], 0
        group.append(i)
        size += cost
    if group:
        for j, r in zip(group, _simulate_stacked([items[j] for j in group])):
            out[j] = r
    return out


def _simulate_stacked(items: list) -> list:
    chains = [it[0] for it in items]
    As = [animated(c, a) for c, a, _, _ in items]
    F = As[0].shape[1]
    sizes = np.array([A.shape[0] for A in As], dtype=np.int64)
    off = np.concatenate([[0], np.cumsum(sizes)])
    P = int(off[-1])
    K = len(items)
    if P == 0:
        return [(np.zeros((F, 0, 3)), A) for A in As]
    A = np.concatenate(As, axis=0)
    chain_of = np.repeat(np.arange(K), sizes)
    parent = np.concatenate([np.where(c.parent >= 0, c.parent + off[k], -1) for k, c in enumerate(chains)])
    damping = np.concatenate([c.damping for c in chains])
    elasticity = np.concatenate([c.elasticity for c in chains])
    stiffness = np.concatenate([c.stiffness for c in chains])
    inert = np.concatenate([c.inert for c in chains])
    radius = np.concatenate([c.radius for c in chains])
    local = np.concatenate([c.local for c in chains], axis=0)
    depth = _depths(parent)
    levels = [np.where(depth == d)[0] for d in range(1, int(depth.max()) + 1)]
    child = parent >= 0
    scale = np.linalg.norm(A[:, :, :3, 0], axis=-1)
    # Per chain and frame: the force (gravity, DynamicBone's relative gravity, constant force) and the
    # component's own motion (what inertia carries over).
    forces = np.zeros((K, F, 3))
    moves = np.zeros((K, F, 3))
    for k, (c, _, obj_pos, _) in enumerate(items):
        g = np.asarray(c.gravity, dtype=np.float64)
        gn = float(np.linalg.norm(g))
        roots = np.where(c.parent < 0)[0]
        force = np.broadcast_to(g, (F, 3)).copy()
        if c.relative_gravity and gn > 0 and len(roots):
            Ak = As[k]
            lg = np.linalg.inv(Ak[roots[0], 0, :3, :3]) @ g
            rf = np.einsum("fij,j->fi", Ak[roots[0], :, :3, :3], lg)
            fdir = g / gn
            force = g[None, :] - fdir[None, :] * np.maximum(rf @ fdir, 0.0)[:, None]
        forces[k] = force + np.asarray(c.force, dtype=np.float64)[None, :]
        op = np.asarray(obj_pos, dtype=np.float64)
        moves[k, 1:] = op[1:] - op[:-1]
    cols = [(k, it[3]) for k, it in enumerate(items) if it[3]]
    pos = A[:, 0, :3, 3].copy()
    prev = pos.copy()
    res = np.zeros((F, P, 3))
    res[0] = pos
    child3 = child[:, None]
    keep = (1.0 - damping)[:, None]
    for t in range(1, F):
        rmove = moves[chain_of, t] * inert[:, None]
        v = pos - prev
        new_prev = np.where(child3, pos + rmove, pos)
        stepped = pos + v * keep + forces[chain_of, t] + rmove
        pos = np.where(child3, stepped, A[:, t, :3, 3])
        prev = np.where(child3, new_prev, pos)
        for idx in levels:
            p0 = parent[idx]
            rest_len = np.linalg.norm(A[p0, t, :3, 3] - A[idx, t, :3, 3], axis=1)
            target = np.einsum("pij,pj->pi", A[p0, t, :3, :3], local[idx, :3, 3]) + pos[p0]
            q = pos[idx]
            q = q + (target - q) * elasticity[idx, None]
            stiff = stiffness[idx]
            d = target - q
            dl = np.linalg.norm(d, axis=1)
            maxlen = rest_len * (1.0 - stiff) * 2.0
            over = (stiff > 0) & (dl > maxlen) & (dl > 1e-12)
            q[over] += d[over] * ((dl[over] - maxlen[over]) / dl[over])[:, None]
            if cols:
                ck = chain_of[idx]
                rad = radius[idx] * scale[idx, t]
                for k, cl in cols:
                    m = ck == k
                    if m.any():
                        q[m] = _collide(q[m], rad[m], cl, t)
            dd = pos[p0] - q
            ln = np.linalg.norm(dd, axis=1)
            ok = ln > 1e-12
            q[ok] += dd[ok] * ((ln[ok] - rest_len[ok]) / ln[ok])[:, None]
            pos[idx] = q
        res[t] = pos
    result = []
    for k, c in enumerate(chains):
        o = res[:, off[k]:off[k + 1]].copy()
        if c.weight < 1.0:
            anim = np.transpose(As[k][:, :, :3, 3], (1, 0, 2))
            o = anim + (o - anim) * c.weight
        result.append((o, As[k]))
    return result


# ---- Prop skin follow (props' dynamic bones) ------------------------------------------------------

def bone_motion(rel: np.ndarray, samples: np.ndarray) -> np.ndarray:
    """(F, 4, 4) matrices of one bone -> (S, 4, 4) rigid motions from the first sample to each sample."""
    m = rel[samples]
    return m @ np.linalg.inv(m[0])


def fit_two_bone(X: np.ndarray, G: np.ndarray, dist: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Which bones carry each vertex of a skinned prop, learnt from its recorded motion (the export
    has the prop's baked vertices and bones per frame, not its skin weights).

    X: (S, N, 3) vertex positions at S sample frames; G: (J, S, 4, 4) each candidate bone's rigid
    motion from the first sample (candidate 0 should be the identity: the prop itself). dist: (J, N)
    vertex-to-bone distances, a tie-break for bones whose recorded motion can't tell them apart.
    Returns (bones (N, 2), weight of the first (N,)): X[s] ~ w G[b0,s] X[0] + (1 - w) G[b1,s] X[0].
    """
    S, N = X.shape[0], X.shape[1]
    J = G.shape[0]
    x0 = np.concatenate([X[0], np.ones((N, 1))], axis=1)
    resid = np.empty((J, N))
    for j in range(J):
        pred = np.einsum("sij,nj->sni", G[j, :, :3, :], x0)
        resid[j] = ((pred - X) ** 2).sum(axis=2).mean(axis=0)
    score = resid.copy()
    if dist is not None:
        top = max(float(score.max()), 1e-12)
        score = score + 1e-6 * top * dist / max(float(dist.max()), 1e-12) + 1e-12 * dist
    order = np.argsort(score, axis=0, kind="stable")
    if J == 1:
        return np.zeros((N, 2), dtype=np.int64), np.ones(N)
    # The best blend of two among the few best single bones (a vertex between two bones fits neither
    # alone; its best single fit can even be the prop itself).
    top = order[:min(4, J)].T  # (N, K)
    best_r = np.full(N, np.inf)
    b = np.stack([top[:, 0], top[:, 1]], axis=1)
    w = np.ones(N)
    preds = [np.einsum("nsij,nj->sni", G[top[:, k]][:, :, :3, :], x0) for k in range(top.shape[1])]
    for i in range(top.shape[1]):
        for k in range(i + 1, top.shape[1]):
            d = preds[i] - preds[k]
            den = (d * d).sum(axis=(0, 2))
            num = ((X - preds[k]) * d).sum(axis=(0, 2))
            wi = np.where(den > 1e-12, np.clip(num / np.maximum(den, 1e-12), 0.0, 1.0), 1.0)
            r = ((wi[None, :, None] * preds[i] + (1 - wi[None, :, None]) * preds[k] - X) ** 2).sum(axis=2).mean(axis=0)
            # Tie-break as for single bones: the pair of the better-ranked (nearer) bones wins.
            r = r + 1e-9 * (score[top[:, i], np.arange(N)] + score[top[:, k], np.arange(N)]) + 1e-15 * (i + k)
            better = r < best_r
            best_r = np.where(better, r, best_r)
            b[better, 0], b[better, 1] = top[better, i], top[better, k]
            w = np.where(better, wi, w)
    return b.astype(np.int64), w


def follow_bones(X: np.ndarray, X0: np.ndarray, deltas: dict, bones: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """Moves recorded vertices X (n, N, 3) the way their bones' simulation differs from the recording:
    X + sum_j w_j (S_j - R_j) R_j(ref)^-1 X0, with X0 (N, 3) the vertices at the reference frame the
    weights were fitted from and deltas {candidate: (n, 4, 4) (simulated - recorded pose) times the
    inverse recorded pose at the reference frame}. Exact linear blend skinning when the recording is,
    and whatever else the recording holds (its own deformation) is kept. Candidates without a delta
    stay as recorded."""
    out = X.astype(np.float64, copy=True)
    x0 = np.concatenate([X0, np.ones((len(X0), 1))], axis=1)
    for j, D in deltas.items():
        for slot, w in ((0, weight), (1, 1.0 - weight)):
            m = bones[:, slot] == j
            if not m.any():
                continue
            out[:, m] += np.einsum("fij,nj->fni", D[:, :3, :], x0[m]) * w[m][None, :, None]
    return out


def solved_matrices(chain: Chain, positions: np.ndarray, A: np.ndarray) -> np.ndarray:
    """(P, F, 4, 4) world matrices as DynamicBone applies them: each transform with one child turns
    so its rest direction to that child points at the child's simulated position, then the child is
    placed at its position."""
    P = len(chain.parent)
    W = A.copy()
    pos = np.transpose(positions, (1, 0, 2))  # (P, F, 3)
    for i in range(P):
        p0 = chain.parent[i]
        if p0 < 0:
            continue
        if chain.child_count[p0] <= 1:
            v = np.einsum("fij,j->fi", W[p0, :, :3, :3], chain.local[i, :3, 3])
            r = from_to(v, pos[i] - pos[p0])
            W[p0, :, :3, :3] = r @ W[p0, :, :3, :3]
        if chain.has_transform[i]:
            W[i] = W[p0] @ chain.local[i]
            W[i, :, :3, 3] = pos[i]
    return W


# ---- Particles ----------------------------------------------------------------------------------

def curve_value(c: dict | None, default: float = 0.0) -> float:
    """A representative value of a Unity MinMaxCurve: the constant, the middle of two constants, or
    the curve's average times its multiplier."""
    if not c:
        return default
    mode = c.get("mode", "constant")
    if mode == "constant":
        return float(c.get("value", default))
    if mode == "twoconstants":
        return 0.5 * (float(c.get("min", default)) + float(c.get("max", default)))
    keys = c.get("curve") or []
    vals = [float(k[1]) for k in keys] or [1.0]
    return float(c.get("multiplier", 1.0)) * float(np.mean(vals))


def curve_range(c: dict | None, default: float = 0.0) -> tuple[float, float]:
    if not c:
        return default, default
    if c.get("mode") == "twoconstants":
        return float(c.get("min", default)), float(c.get("max", default))
    v = curve_value(c, default)
    return v, v


def color_value(g: dict | None, default=(1.0, 1.0, 1.0, 1.0)) -> tuple:
    if not g:
        return tuple(default)
    mode = g.get("mode", "color")
    if mode == "color" and g.get("color"):
        return tuple(float(x) for x in g["color"])
    if mode == "twocolors" and g.get("min") and g.get("max"):
        return tuple(0.5 * (float(a) + float(b)) for a, b in zip(g["min"], g["max"]))
    grad = g.get("gradient")
    if grad:
        cs = grad.get("colors") or []
        al = grad.get("alphas") or []
        rgb = [float(np.mean([k[i] for k in cs])) for i in (1, 2, 3)] if cs else [1.0, 1.0, 1.0]
        a = float(np.mean([k[1] for k in al])) if al else 1.0
        return (*rgb, a)
    return tuple(default)


def gradient_stops(g: dict | None) -> list[tuple]:
    """(position, r, g, b, a) stops of a colour-over-lifetime gradient, for a colour ramp."""
    if not g:
        return []
    grad = g.get("gradient")
    if not grad:
        c = color_value(g)
        return [(0.0, *c), (1.0, *c)]
    cs = sorted(grad.get("colors") or [[0, 1, 1, 1]], key=lambda k: k[0])
    al = sorted(grad.get("alphas") or [[0, 1]], key=lambda k: k[0])
    times = sorted({float(k[0]) for k in cs} | {float(k[0]) for k in al})
    ct = [k[0] for k in cs]
    at = [k[0] for k in al]
    out = []
    for t in times:
        rgb = [float(np.interp(t, ct, [k[i] for k in cs])) for i in (1, 2, 3)]
        a = float(np.interp(t, at, [k[1] for k in al]))
        out.append((t, *rgb, a))
    return out


def particle_settings(info: dict, fps: float, emitting: np.ndarray, frame_start: int = 1) -> dict:
    """Blender particle settings for one exported particle system. `emitting` is the per-frame flag
    of its emitter channel; emission runs from the first to the last emitting frame (count 0 when it
    never emits). "drawn" is False when the game's renderer for it is off."""
    emitting = np.asarray(emitting, dtype=bool)
    on = np.where(emitting)[0]
    first = int(on[0]) if len(on) else 0
    last = int(on[-1]) if len(on) else 0
    seconds = max((last - first + 1) / fps, 1.0 / fps)
    em = info.get("emission") or {}
    rate = curve_value(em.get("rate_over_time"), 10.0) if em.get("enabled", True) else 0.0
    bursts = sum(0.5 * (float(b.get("min", 0)) + float(b.get("max", 0))) * max(int(b.get("cycles", 1) or 1), 1)
                 for b in (em.get("bursts") or []))
    count = int(round(rate * seconds + bursts))
    life = max(curve_value(info.get("start_lifetime"), 5.0), 1.0 / fps)
    alive_cap = int(info.get("max_particles", 1000) or 1000)
    # Never more alive at once than the game allowed.
    count = int(min(count, alive_cap * max(1.0, seconds / life)))
    if not len(on):
        count = 0  # never emitting in the recording: nothing was made in the game either
    renderer = info.get("renderer") or {}
    shape = info.get("shape") or {}
    smin, smax = curve_range(info.get("start_size"), 1.0)
    speed = curve_value(info.get("start_speed"), 5.0)
    kind = shape.get("type", "cone") if shape.get("enabled", True) else "point"
    emit_from = {"sphere": "VOLUME", "hemisphere": "VOLUME", "box": "VOLUME", "boxshell": "FACE",
                 "mesh": "FACE", "circle": "FACE", "cone": "FACE", "conevolume": "VOLUME"}.get(kind, "VERT")
    angle = float(shape.get("angle", 25.0) or 0.0)
    return {
        "count": max(count, 0),
        "frame_start": frame_start + first,
        "frame_end": frame_start + max(last, first),
        "lifetime": life * fps,
        "lifetime_random": 0.0,
        "normal_factor": speed,
        "factor_random": speed * float(np.clip(angle / 90.0, 0.0, 1.0)) if kind.startswith("cone") else
        speed * float(shape.get("random_direction", 0.0) or 0.0),
        "particle_size": 0.5 * (smin + smax),
        "size_random": float(np.clip((smax - smin) / max(smax, 1e-6), 0.0, 1.0)),
        "gravity": curve_value(info.get("gravity_modifier"), 0.0),
        "emit_from": emit_from,
        "shape": kind,
        "shape_radius": float(shape.get("radius", 1.0) or 1.0),
        "shape_box": [float(x) for x in (shape.get("box") or [1, 1, 1])],
        "color": color_value(info.get("start_color")),
        "color_over_life": gradient_stops(info.get("color_over_lifetime")),
        "additive": renderer.get("blend") == "add",
        # Unity draws nothing for a system whose ParticleSystemRenderer is off (state when exported).
        "drawn": bool(renderer.get("enabled", True)),
        "render_mode": str(renderer.get("render_mode") or "billboard"),
        "loop": bool(info.get("loop", True)),
    }


# ---- Fog ----------------------------------------------------------------------------------------

def fog_volume(color, start: float, height: float) -> dict:
    """A volume's settings for Studio's height fog: Unity's fog colour, and a density that dims to
    about a third at twice the start distance plus 20 m. Approximate: Unity's GlobalFog is a screen
    effect with its own falloff."""
    start = max(float(start), 0.0)
    return {"color": tuple(float(c) for c in list(color)[:3]),
            "density": 1.0 / (2.0 * start + 20.0),
            "height": max(float(height), 1.0)}


# ---- Modifier order -----------------------------------------------------------------------------

DEFORMERS = ("ARMATURE", "MESH_CACHE", "CLOTH")


def subdivision_index(modifier_types: list[str]) -> int:
    """Where a Subdivision Surface modifier goes: after the armature, the Unity cloth cache and any
    cloth simulation (so it smooths the moving mesh), before KKBP's outline Solidify (so the outline
    follows the smooth surface) and everything after it."""
    deformers = [i for i, t in enumerate(modifier_types) if t in DEFORMERS]
    if deformers:
        return deformers[-1] + 1
    solid = [i for i, t in enumerate(modifier_types) if t == "SOLIDIFY"]
    return solid[0] if solid else len(modifier_types)
