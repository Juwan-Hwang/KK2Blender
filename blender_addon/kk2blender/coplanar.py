"""Coincident cut-out parts, drawn the way the game draws them.

A card can wear the same accessory mesh twice in the same place, each copy with its own texture that
cuts away all but its own patch: two halves of a lettered cape, a decal over a plain copy. The game
clips every pixel of a cut-out shader in all of its passes, so each copy shows only its patch and the
copies never overlap.

EEVEE draws dithered materials (KKBP's cut-out materials) with a depth prepass that evaluates their
alpha, then shades each surface where its depth equals the prepass depth. Two surfaces at exactly the
same depth both pass that test, so the copy shaded last paints its clipped pixels over the other copy's
patch. KKBP's light and dark textures are black where the game texture is clear, so the patch turns
into a flat black panel.

The fix gives every copy after the first a Displace modifier that lifts it a fraction of a millimetre
along its normals, after the armature (and the cloth cache) and before KKBP's outline shell. The copies
then have distinct depths: in front, the clipped pixels let the copy behind show through, as in the game.
The lift is far below anything visible; disable the modifier to get the plain KKBP result back.
"""

from __future__ import annotations

import numpy as np

MODIFIER = "KK2Blender coplanar lift"
STEP = 0.0002  # metres per copy: well inside KKBP's 0.5 mm outline shell, well above EEVEE's depth precision
TOLERANCE = 1e-5  # metres: vertices this close count as the same place
OUTLINE_MODIFIER = "Outline Modifier"  # KKBP's outline shell


def coincident_groups(positions: dict[str, np.ndarray], tol: float = TOLERANCE) -> list[list[str]]:
    """Groups of names whose vertex arrays ((n, 3), same space) match vertex for vertex within `tol`.
    Each group has two or more names, sorted; singletons are left out."""
    by_count: dict[int, list[str]] = {}
    for name in sorted(positions):
        co = np.asarray(positions[name], dtype=np.float64).reshape(-1, 3)
        if len(co):
            by_count.setdefault(len(co), []).append(name)
    groups = []
    for names in by_count.values():
        reps: list[list[str]] = []
        for name in names:
            co = np.asarray(positions[name], dtype=np.float64).reshape(-1, 3)
            for g in reps:
                ref = np.asarray(positions[g[0]], dtype=np.float64).reshape(-1, 3)
                if np.allclose(co, ref, rtol=0.0, atol=tol):
                    g.append(name)
                    break
            else:
                reps.append([name])
        groups.extend(g for g in reps if len(g) > 1)
    return sorted(groups)


def lifts(groups: list[list[str]], step: float = STEP) -> dict[str, float]:
    """How far each copy is lifted: the first of each group stays, the k-th moves k steps."""
    out = {}
    for g in groups:
        for k, name in enumerate(g[1:], start=1):
            out[name] = k * step
    return out


def _cut_out(obj) -> bool:
    """Whether the part draws a dithered (cut-out or dithered-alpha) material of its own, not an outline."""
    for mat in obj.data.materials:
        if mat is None or mat.get("kkbp_outline") is not None:
            continue
        if getattr(mat, "surface_render_method", None) == "DITHERED":
            return True
    return False


def _world_positions(obj) -> np.ndarray:
    me = obj.data
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    m = np.array(obj.matrix_world)
    return co @ m[:3, :3].T + m[:3, 3]


def _add_lift(obj, strength: float):
    import bpy
    mod = obj.modifiers.get(MODIFIER) or obj.modifiers.new(MODIFIER, "DISPLACE")
    mod.direction = "NORMAL"
    mod.space = "LOCAL"
    mod.mid_level = 0.0
    mod.strength = strength
    mod.show_expanded = False
    names = [m.name for m in obj.modifiers]
    if OUTLINE_MODIFIER in names and names.index(MODIFIER) > names.index(OUTLINE_MODIFIER):
        with bpy.context.temp_override(object=obj):
            bpy.ops.object.modifier_move_to_index(modifier=MODIFIER, index=names.index(OUTLINE_MODIFIER))
    return mod


def apply(parts, log=print) -> int:
    """Lifts the coincident copies among `parts` (a character's mesh objects) where one of them is cut
    out. Returns how many objects got a lift. Running it again only updates the lifts."""
    meshes = [o for o in parts if getattr(o, "type", None) == "MESH" and len(o.data.vertices)]
    by_name = {o.name: o for o in meshes}
    groups = [g for g in coincident_groups({o.name: _world_positions(o) for o in meshes})
              if any(_cut_out(by_name[n]) for n in g)]
    moved = lifts(groups)
    for name, strength in moved.items():
        _add_lift(by_name[name], strength)
    if moved:
        shown = ", ".join(" = ".join(g) for g in groups[:5])
        log(f"lifted {len(moved)} coincident cut-out part(s) apart so EEVEE doesn't paint one over the other: {shown}")
    return len(moved)
