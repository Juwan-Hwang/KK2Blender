"""Alpha-blended surfaces and EEVEE's draw order (0.1.20).

EEVEE draws a BLENDED material without writing depth, after everything opaque, one object after
another from far to near, and it measures "far" by the object's origin alone (the dot product of the
object's location with the camera's forward axis; eevee_pipeline.cc, ForwardPipeline::material_transparent_add).
A character's meshes have their origin at the armature, which stands at the Studio character root;
many Studio scenes move characters by their bones (KKPE, folders, animation), so the root, and with it
every character mesh's origin, can sit metres away from where the character is drawn. Items parented
to a map or folder root have the same problem. So blended surfaces were drawn in the wrong order: a
Studio cube held in front of the camera as a black screen, parented to a map root far behind the
camera, sorted as the farthest object and was drawn first, and the characters' blended eyes were drawn
over it (kk2b_20261218_153304, s002 frames 31-60); a character's blended hair, hair copies and veil all
share one origin and were drawn in arbitrary order (see-through, washed-out hair).

Unity sorts its transparent queue by each renderer's bounds, so the game gets this right. A DITHERED
material writes depth like an opaque one (EEVEE resolves its alpha over the render samples), so it is
drawn in the right place whatever its origin: this module turns item materials and every character
material but the face overlays from BLENDED into DITHERED.
"""

from __future__ import annotations

TAG = "kk2b_dithered"   # set on a material this module changed (its render method was BLENDED)


def dither(materials) -> list:
    """Sets every BLENDED material among `materials` to DITHERED (each once); returns their names."""
    done = []
    seen = set()
    for mat in materials:
        if mat is None or id(mat) in seen:
            continue
        seen.add(id(mat))
        if getattr(mat, "surface_render_method", None) == "BLENDED":
            mat.surface_render_method = "DITHERED"
            if hasattr(mat, "use_transparent_shadow"):
                mat.use_transparent_shadow = True
            mat[TAG] = True
            done.append(mat.name)
    return done


# The face's overlays: thin cards on or just in front of the face, drawn by the game over the face and
# (with KK's per-character setting) over the front hair. They stay BLENDED: their soft edges need real
# blending, and they all sit on the head, so drawing them last over the opaque face is right.
FACE_OVERLAY_ROLES = frozenset({"eye_l", "eye_r", "eye_white", "eyebrow", "eyelash", "eyelid",
                                "eyeline_upper", "eyeline_lower", "eyeline_shadow", "nose_line", "tears",
                                "gag_eyes"})
_FACE_OVERLAY_WORDS = ("eye", "mayuge", "namida", "tear", "matuge", "noseline", "nose_line", "hitomi")


def is_face_overlay(mat, role=None) -> bool:
    role = role if role is not None else mat.get("kkbp_role")
    if role is not None:
        return role in FACE_OVERLAY_ROLES
    low = getattr(mat, "name", "").lower()
    return any(w in low for w in _FACE_OVERLAY_WORDS)


def dither_character(materials, role_of=None) -> list:
    """Dithers a character's BLENDED materials but its face overlays and KKBP's outline copies (outlines.py
    handles those): all of a character's meshes share the armature's origin, so EEVEE can't order its
    blended hair, hair copies, veils and see-through clothes against each other or against the scene.
    role_of: optional {kkbp_id: role} from the bundle, for materials without a kkbp_role tag."""
    from . import outlines
    role_of = role_of or {}
    pick = []
    for mat in materials:
        if mat is None or outlines.is_outline(mat):
            continue
        role = mat.get("kkbp_role")
        if role is None:
            role = role_of.get(mat.get("kkbp_id"))
        if is_face_overlay(mat, role):
            continue
        pick.append(mat)
    return dither(pick)
