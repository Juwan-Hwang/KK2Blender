"""Applies one character's bake to its KKBP import: bones, root, expressions, visibility, eye looks."""

from __future__ import annotations

import bpy
import numpy as np
from mathutils import Matrix

from . import anim, face, k2t, matching, pose, shapes, space, visibility

OUTFIT = "kkbp_outfit"  # KKBP's custom property: the Outfit an object or bone belongs to
ID = "kkbp_id"  # KKBP's custom property: a material's bundle Id
EYE_WIDE_OPEN = "Eye Wide Open"  # KKBP 2026.12.11+: the old Basis, a key on the Eye Default rest face


def _np(m: Matrix) -> np.ndarray:
    return np.array([list(r) for r in m], dtype=np.float64)


def _frames(n: int, start: int) -> np.ndarray:
    return np.arange(n, dtype=np.float64) + start


class CharacterBake:
    def __init__(self, ch, bundle, tracks: k2t.TrackFile, frame_start: int, log):
        self.ch = ch
        self.bundle = bundle
        self.tracks = tracks
        self.frame_start = frame_start
        self.log = log
        self.n = tracks.frame_count
        status = tracks.full("status") if "status" in tracks else np.zeros((self.n, len(face.STATUS)))
        self.status = status
        self.coordinate = np.nan_to_num(status[:, 0], nan=-1).round().astype(int)
        self.map = self._load_map()

    def _load_map(self) -> dict:
        """kk2blender.json, which bundles written by our Studio exporter carry: bundle Id -> the
        game transform path of each bone, mesh and material, so matching to the bake is exact.
        KKBP's own bundles don't have it; then names are matched (matching.py)."""
        import json
        path = getattr(self.bundle, "path", None)
        if path is None:
            return {}
        f = path / "kk2blender.json"
        if not f.exists():
            return {}
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def mapped(self, kind: str) -> dict:
        return self.map.get(kind) or {}

    # --- bones -------------------------------------------------------------------------------

    def apply_bones(self):
        arm = self.ch.armature
        if arm is None:
            self.log("no armature")
            return
        bone_paths = [n[len("bone:"):] for n in self.tracks.names("bone:")]
        present = {p: self.tracks.present("bone:" + p) for p in bone_paths}
        allowed = {}
        for b in arm.data.bones:
            outfit = b.get(OUTFIT)
            if outfit is not None:
                worn = self.coordinate == int(outfit)
                allowed[b.name] = {p for p, pr in present.items() if (pr & worn).any()}
        skeleton = self.bundle.skeleton
        bones = [(b.id, b.name, b.parent) for b in skeleton.bones if b.id in arm.data.bones]
        known = self.mapped("bones")
        if known:
            present_paths = set(bone_paths)
            matches = {bid: matching.Match(known[bid]["path"]) for bid, _, _ in bones
                       if bid in known and known[bid].get("path") in present_paths}
        else:
            matches = matching.match_bones(bones, bone_paths, allowed)
        ambiguous = [bid for bid, m in matches.items() if m.ambiguous]
        if ambiguous:
            self.log(f"{len(ambiguous)} bones matched one of several same-named transforms: {', '.join(ambiguous[:8])}")
        missing = [b[0] for b in bones if b[0] not in matches]
        if missing:
            self.log(f"{len(missing)} KKBP bones have no baked transform and stay at rest: {', '.join(missing[:8])}")

        rest = pose.rest_matrices([pose.RestBone(b.id, b.name, b.parent, b.translation, b.rotation, b.game_scale)
                                   for b in skeleton.bones])
        ml = {b.name: _np(b.matrix_local) for b in arm.data.bones}
        parents = {b.name: (b.parent.name if b.parent else None) for b in arm.data.bones}
        by_id = {b.id: b for b in skeleton.bones}
        try:
            # Remembered for the experimental bone physics (physics.py); changes nothing on its own.
            from . import physics
            physics.store_bone_map(arm, matches, rest, {b.id: b.game_scale for b in skeleton.bones}, self.tracks.header)
        except Exception as e:
            self.log(f"bone map not stored: {e}")
        posed = {}
        for bid, m in matches.items():
            rows = pose.fill_gaps(self.tracks.full("bone:" + m.path))
            if np.isnan(rows).all():
                continue
            posed[bid] = pose.posed_matrices(rows, rest[bid], ml[bid], by_id[bid].game_scale)
        # One bone's basis at a time (keyed, then dropped): a long clip's skeleton is gigabytes of matrices.
        basis = pose.iter_basis_matrices(posed, parents, ml, self.n)

        # The bake already holds the game's joint corrections and look-at; KKBP's own constraints and
        # drivers on these bones would apply them twice.
        for name in posed:
            pb = arm.pose.bones[name]
            for c in list(pb.constraints):
                pb.constraints.remove(c)
            pb.rotation_mode = "QUATERNION"
        if arm.animation_data:
            for d in list(arm.animation_data.drivers):
                if d.data_path.startswith('pose.bones["') and d.data_path.split('"')[1] in posed:
                    arm.animation_data.drivers.remove(d)

        curves = anim.Curves(arm, f"{arm.name} (KK2Blender)")
        frames = _frames(self.n, self.frame_start)
        for name, mats in basis:
            loc, quat, scale = space.decompose(mats)
            del mats
            path = f'pose.bones["{name}"]'
            for i in range(3):
                curves.curve(path + ".location", i, frames, loc[:, i], group=name)
            for i in range(4):
                curves.curve(path + ".rotation_quaternion", i, frames, quat[:, i], group=name)
            for i in range(3):
                curves.curve(path + ".scale", i, frames, scale[:, i], group=name, eps=1e-5)
        self.log(f"animated {len(posed)} bones over {self.n} frames")

    def apply_root(self):
        """The character root's world transform (Studio position, rotation, scale) on the armature."""
        arm = self.ch.armature
        if arm is None or "root" not in self.tracks:
            return
        rows = pose.fill_gaps(self.tracks.full("root"))
        m = space.unity_to_blender(space.rows_to_matrices(rows)) @ _np(arm.matrix_world)
        loc, quat, scale = space.decompose(m)
        arm.rotation_mode = "QUATERNION"
        curves = anim.Curves(arm, f"{arm.name} (KK2Blender)")
        frames = _frames(self.n, self.frame_start)
        for i in range(3):
            curves.curve("location", i, frames, loc[:, i], group="Object Transforms")
        for i in range(4):
            curves.curve("rotation_quaternion", i, frames, quat[:, i], group="Object Transforms")
        for i in range(3):
            curves.curve("scale", i, frames, scale[:, i], group="Object Transforms", eps=1e-5)

    # --- expressions -------------------------------------------------------------------------

    def raw_shape_weights(self) -> dict[str, np.ndarray]:
        """{"raw:<game blend shape name>": (frames,) weight 0..1} from every skinned renderer's baked
        blend shape weights. KK's blend shape names carry their mesh ("eye_face.f00_def_op",
        "kuti_ha.ha00_def_op"), so a name means the same shape wherever it is."""
        return shapes.by_name(self.shape_weights_by_renderer())

    def shape_weights_by_renderer(self) -> dict[str, dict[str, np.ndarray]]:
        if getattr(self, "_shape_cache", None) is None:
            self._shape_cache = shapes.per_renderer(
                self.tracks.header.get("renderers", {}),
                lambda ch: self.tracks.full(ch) if ch in self.tracks else None)
        return self._shape_cache

    def renderer_paths_of(self, obj) -> list[str]:
        """The game renderer paths of the bundle meshes whose materials an object has."""
        ids = {m.get(ID) for m in obj.data.materials if m is not None and m.get(ID)}
        known = self.mapped("meshes")
        paths = []
        for p in self.bundle.passes:
            for mesh in p.meshes:
                path = known.get(mesh.id, {}).get("path")
                if path and ids.intersection(mesh.materials) and path not in paths:
                    paths.append(path)
        return paths

    def apply_raw_face(self) -> int:
        """Keys the game's own blend shapes, exported as "raw:" shape keys, with the game's weights
        every frame: blinks, pattern blends, mouth movement and every plugin's shape changes exactly.
        Returns how many keys were driven; 0 when the bundle has no raw keys."""
        weights = None
        frames = _frames(self.n, self.frame_start)
        done = 0
        for obj in self.ch.parts():
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            key = obj.data.shape_keys
            raw = [kb.name for kb in key.key_blocks if kb.name.startswith("raw:")]
            if not raw:
                continue
            if weights is None:
                weights = self.raw_shape_weights()
            # Clothing mods reuse shape names ("Key 1"): the object's own renderers' weights come first.
            local = shapes.for_object(self.renderer_paths_of(obj), self.shape_weights_by_renderer(), weights)
            if key.animation_data:
                for d in list(key.animation_data.drivers):
                    if d.data_path.startswith('key_blocks["raw:'):
                        key.animation_data.drivers.remove(d)
            curves = anim.Curves(key, f"{obj.name} face (KK2Blender)")
            for name in raw:
                w = local.get(name)
                if w is None:
                    continue
                curves.curve(f'key_blocks["{name}"].value', 0, frames, np.clip(w, 0.0, 1.0), group="Game shapes")
                done += 1
            # The finished pattern keys would add to the same shapes: they stay at 0. Tear and gag-eye
            # keys also show their meshes (KKBP rests those inside the head), so they stay driven.
            pattern_keys = {r.target for r in self.bundle.expressions.records
                            if r.category in ("eye", "mouth", "eyebrow")}
            for kb in key.key_blocks:
                if kb.name in pattern_keys:
                    kb.value = 0.0
        if done:
            self.log(f"animated {done} game blend shapes")
            self.hold_eyes_wide_open()
            self.apply_gag_eyes()
        return done

    def hold_eyes_wide_open(self):
        """KKBP 2026.12.11+ (ADR 0068) rests the face on "Eye Default": the Basis and every key that isn't
        an eye or gag pattern (our raw: game shapes) get Eye Default's offset, and "Eye Default" becomes
        "Eye Wide Open", the old Basis. The game's own shapes already hold the game's eye openness, so
        with "Eye Wide Open" at 1 the face is the game's own (the offset cancels);
        at 0 it would be applied twice (eyes more closed, blinks over-closing). Body's key drives the
        tears and gag-eye Parts' keys of the same name (KKBP's expression links)."""
        held = 0
        for obj in self.ch.parts():
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            kb = obj.data.shape_keys.key_blocks.get(EYE_WIDE_OPEN)
            if kb is None or kb == obj.data.shape_keys.reference_key:
                continue
            kb.slider_max = max(kb.slider_max, 1.0)
            kb.value = 1.0
            kb.mute = False
            held += 1
        if held:
            self.log(f"held {EYE_WIDE_OPEN!r} at 1 on {held} mesh(es) (KKBP rests the face on Eye Default)")
        return held

    def apply_gag_eyes(self):
        """With the game's shapes driving the face, KKBP's gag eyes (ADR 0042: one "Gag eyes" key, a
        dropdown on the gag material and correction keys) still show the gag mesh, its texture and
        hide the pupils. Their face shapes would come on top of the game's, so those keys are made
        flat, and the key and the dropdown's number are keyed from the eye set in use."""
        import sys
        from . import kkbp_link
        api = kkbp_link.api()
        pkg = api.__name__.rpartition(".")[0]
        gag = sys.modules.get(pkg + ".steps.gag")
        templates = sys.modules.get(pkg + ".templates")
        if gag is None or templates is None:
            return
        targets = gag.gag_expressions(self.bundle)
        if not targets:
            return
        owner = next((o for o in self.ch.parts() if o.type == "MESH" and o.data.shape_keys
                      and gag.GAG_KEY in o.data.shape_keys.key_blocks), None)
        if owner is None:
            return
        # Flatten the gag key and every correction key.
        for obj in self.ch.parts():
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            kbs = obj.data.shape_keys.key_blocks
            names = [gag.GAG_KEY] + list(gag.corrections(obj))
            for name in names:
                kb = kbs.get(name)
                if kb is None:
                    continue
                base = kb.relative_key
                co = np.empty(len(base.data) * 3, dtype=np.float32)
                base.data.foreach_get("co", co)
                kb.data.foreach_set("co", co)
        # Which gag expression each frame's eye set is, by the game name KKBP recorded.
        by_name = {}
        for r in self.bundle.expressions.records:
            if r.category == "gag" and r.game_name in targets or (r.target in targets and r.game_name):
                by_name.setdefault(r.game_name, targets.index(r.target) + 1)
        eyesets = {int(e["id"]): e for e in self.tracks.header.get("eyesets", [])}
        current = np.nan_to_num(self.status[:, face.STATUS.index("eyeset")], nan=-1).astype(int)
        number = np.zeros(self.n)
        for f, eid in enumerate(current):
            e = eyesets.get(int(eid))
            if e is not None and int(e.get("gag", 0)) > 0:
                number[f] = by_name.get(e.get("name"), 0)
        on = (number > 0).astype(float)
        frames = _frames(self.n, self.frame_start)
        anim.Curves(owner.data.shape_keys, "").curve(f'key_blocks["{gag.GAG_KEY}"].value', 0, frames, on,
                                                     group="Gag eyes", interpolation="CONSTANT")
        for mat in {m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials if m}:
            try:
                _, number_path = templates.picker_paths(mat)
            except Exception:
                continue
            if not number_path:
                continue
            try:
                mat.path_resolve(number_path)
            except ValueError:
                continue
            anim.Curves(mat, f"{mat.name} gag (KK2Blender)").curve(number_path, 0, frames, number,
                                                                    group="Gag eyes", interpolation="CONSTANT")
        if on.any():
            self.log(f"gag eyes keyed on {int(on.sum())} frames")

    def apply_showing_keys(self, records):
        known = self.mapped("meshes")
        frames = _frames(self.n, self.frame_start)
        weights = {}
        for r in records:
            if r.category != "tears" or r.name is None:
                continue
            path = known.get(r.mesh, {}).get("path")
            if path is None or "vis:" + path not in self.tracks:
                continue
            weights[r.target] = np.nan_to_num(self.tracks.full("vis:" + path)[:, 0])
        if not weights:
            # A bundle without the map: tear level 1..3 picks KKBP's tear keys in order.
            weights = face.tear_weights(self.status, records, next((r.mesh for r in records if r.category == "tears"), ""))
        done = 0
        for obj in self.ch.parts():
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            key = obj.data.shape_keys
            names = [kb.name for kb in key.key_blocks if kb.name in weights]
            if not names:
                continue
            curves = anim.Curves(key, "")
            for name in names:
                curves.curve(f'key_blocks["{name}"].value', 0, frames, weights[name], group="Showing",
                             interpolation="CONSTANT")
                done += 1
        if done:
            self.log(f"keyed {done} tear showing keys")

    def apply_face(self):
        raw = self.apply_raw_face() > 0
        records = [face.Expression(r.mesh, r.target, r.category, r.name, r.game_name)
                   for r in self.bundle.expressions.records]
        if raw:
            # Exact game shapes drive the face. Tear meshes rest inside the head; their showing key
            # follows whether the game draws the mesh (gag eyes: apply_gag_eyes).
            self.apply_showing_keys(records)
            return
        if not records:
            return
        header = self.tracks.header
        eyesets = header.get("eyesets", [])
        weights: dict[str, np.ndarray] = {}
        for mesh in sorted({r.mesh for r in records}):
            for cat in ("mouth", "eyebrow"):
                if f"face:{cat}" in self.tracks:
                    keys = face.pattern_keys(records, mesh, cat)
                    weights.update(face.pattern_weights(self.tracks.full(f"face:{cat}"), keys))
            if "face:eyes" in self.tracks:
                weights.update(face.eye_weights(self.tracks.full("face:eyes"),
                                                self.status[:, face.STATUS.index("eyeset")], eyesets, records, mesh))
            weights.update(face.tear_weights(self.status, records, mesh))
        targets = {r.target for r in records}
        frames = _frames(self.n, self.frame_start)
        done = 0
        for obj in self.ch.parts():
            if obj.type != "MESH" or obj.data.shape_keys is None:
                continue
            key = obj.data.shape_keys
            names = [kb.name for kb in key.key_blocks if kb.name in targets]
            if not names:
                continue
            if key.animation_data:
                for d in list(key.animation_data.drivers):
                    if d.data_path.startswith('key_blocks["') and d.data_path.split('"')[1] in names:
                        key.animation_data.drivers.remove(d)
            curves = anim.Curves(key, f"{obj.name} expressions (KK2Blender)")
            for name in names:
                w = weights.get(name)
                values = np.zeros(self.n) if w is None else np.clip(w, 0.0, 1.0)
                curves.curve(f'key_blocks["{name}"].value', 0, frames, values, group="Expressions")
                done += 1
        self.log(f"animated {done} expression keys")

    # --- visibility --------------------------------------------------------------------------

    def mesh_visibility(self) -> dict[str, np.ndarray]:
        """{KKBP mesh id: (frames,) bool}. A Body Pass mesh shows when its renderer drew; an Outfit
        mesh when its outfit was worn and its renderer drew (outfits share renderer names)."""
        renderers = self.tracks.header.get("renderers", {})
        by_leaf: dict[str, list[str]] = {}
        for path, info in renderers.items():
            by_leaf.setdefault(info.get("name") or path.rsplit("/", 1)[-1], []).append(path)
        out = {}
        known = self.mapped("meshes")
        for p in self.bundle.passes:
            for mesh in p.meshes:
                exact = known.get(mesh.id, {}).get("path")
                paths = [exact] if exact else by_leaf.get(mesh.name, [])
                if not paths:
                    continue
                vis = np.zeros(self.n, dtype=bool)
                for path in paths:
                    ch = "vis:" + path
                    if ch in self.tracks:
                        vis |= np.nan_to_num(self.tracks.full(ch)[:, 0]) > 0.5
                if p.kind == "outfit" and p.outfit is not None:
                    vis &= self.coordinate == int(p.outfit)
                out[mesh.id] = vis
        return out

    def apply_visibility(self):
        mesh_vis = self.mesh_visibility()
        if not mesh_vis:
            return
        material_vis: dict[str, np.ndarray] = {}
        for p in self.bundle.passes:
            for mesh in p.meshes:
                if mesh.id not in mesh_vis:
                    continue
                for mat in mesh.materials:
                    material_vis[mat] = material_vis.get(mat, np.zeros(self.n, dtype=bool)) | mesh_vis[mesh.id]
        frames = _frames(self.n, self.frame_start)
        keyed = 0
        parts_hidden: dict = {}  # material -> (frames,) bool hidden while its object shows
        for obj in self.ch.parts():
            if obj.type != "MESH":
                continue
            by_id = {m.get(ID): m for m in obj.data.materials if m is not None and m.get(ID)}
            visible, parts = visibility.object_and_parts(list(by_id), material_vis, self.n)
            if visible is None:
                continue
            # A mesh the game hides while others in the same object show (KKBP joins the Body Pass into
            # one object) is hidden by its material's Hidden parameter.
            for mid, mask in parts.items():
                mat = by_id[mid]
                parts_hidden[mat] = parts_hidden.get(mat, np.zeros(self.n, dtype=bool)) | mask
            if visible.all():
                continue
            hidden = (~visible).astype(np.float64)
            curves = anim.Curves(obj, f"{obj.name} visibility (KK2Blender)")
            curves.curve("hide_render", 0, frames, hidden, group="Visibility", interpolation="CONSTANT")
            curves.curve("hide_viewport", 0, frames, hidden, group="Visibility", interpolation="CONSTANT")
            keyed += 1
        self.log(f"keyed visibility on {keyed} objects")
        if parts_hidden:
            self.apply_hidden_materials(parts_hidden)

    def apply_hidden_materials(self, hidden: dict):
        """Keys KKBP's Hidden parameter on materials whose mesh the game didn't draw on some frames."""
        import sys
        from . import kkbp_link
        try:
            pkg = kkbp_link.api().__name__.rpartition(".")[0]
        except kkbp_link.KkbpMissing:
            return
        templates = sys.modules.get(pkg + ".templates")
        if templates is None:
            return
        from . import outlines
        frames = _frames(self.n, self.frame_start)
        outline_copies = outlines.copies_of(m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials)
        done, unable, shells = [], [], 0
        for mat, mask in hidden.items():
            values = mask.astype(np.float64)
            targets = [mat] + outline_copies.get(str(mat.get(ID)), [])
            for target in targets:
                try:
                    socket = templates.param(target, "hidden")
                except Exception:
                    if target is mat:
                        unable.append(mat.name)
                    continue
                if np.all(values == values[0]):
                    socket.default_value = float(values[0])
                else:
                    anim.Curves(socket.id_data, f"{socket.id_data.name} hidden (KK2Blender)").curve(
                        socket.path_from_id() + ".default_value", 0, frames, values, group="Visibility",
                        interpolation="CONSTANT")
                if target is mat:
                    done.append(mat.name)
                else:
                    shells += 1
        if done:
            self.log(f"hid {len(done)} materials while the game didn't draw their mesh: {', '.join(sorted(done)[:8])}"
                     + (f" (and {shells} outline copies with them)" if shells else ""))
        if unable:
            self.log(f"materials the game hid but KKBP can't hide: {', '.join(sorted(unable)[:8])}")

    def apply_outfit_schedule(self):
        """Keys the outfit worn on each frame on the armature, for the body textures (outfits.py)."""
        arm = self.ch.armature
        if arm is None or not len(self.coordinate):
            return
        from . import outfits
        arm[outfits.PROP] = float(self.coordinate[0])
        arm[outfits.KEY] = self.ch.key
        anim.Curves(arm, "").curve(f'["{outfits.PROP}"]', 0, _frames(self.n, self.frame_start),
                                   self.coordinate.astype(float), group="Outfit", interpolation="CONSTANT")

    # --- material values ------------------------------------------------------------------

    # Game shader property -> KKBP Material Template parameters it sets (KKBP's templates name their
    # parameters after the game's, see its library/descriptions.py).
    MATERIAL_PARAMS = {
        "_Color": ("color", "color_alpha"), "_Color2": ("color2", "color2_alpha"),
        "_Color3": ("color3", "color3_alpha"), "_ShadowColor": ("shadow_color", None),
        "_shadowcolor": ("shadow_color", None), "_overcolor1": ("overlay_color1", "overlay_color1_alpha"),
        "_overcolor2": ("overlay_color2", "overlay_color2_alpha"), "_SpecularColor": ("specular_color", None),
    }

    def apply_material_values(self):
        """Keys the material values the game changed during the clip (a blush coming up, colours a
        plugin animated) on the KKBP materials that have a matching parameter. Values that never
        change are left as KKBP set them from the bundle."""
        import sys
        from . import kkbp_link, look
        try:
            pkg = kkbp_link.api().__name__.rpartition(".")[0]
        except kkbp_link.KkbpMissing:
            return
        templates = sys.modules.get(pkg + ".templates")
        info = self.tracks.header.get("materials", {})
        if templates is None or not info:
            return
        by_game_name: dict[str, list[str]] = {}
        for ch_name, meta in info.items():
            by_game_name.setdefault(meta.get("material", ""), []).append(ch_name)
        game_name_of = {m.id: m.name for m in self.bundle.materials}
        frames = _frames(self.n, self.frame_start)
        keyed, unmatched = 0, set()
        for mat in {m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials if m}:
            gname = game_name_of.get(mat.get(ID))
            where = self.mapped("materials").get(mat.get(ID), {})
            exact = f"mat:{where.get('path')}:{where.get('slot')}" if where.get("path") else None
            channels = [exact] if exact in info else by_game_name.get(gname, []) + by_game_name.get(f"{gname} (Instance)", [])
            if not channels:
                continue
            ch_name = channels[0]
            meta = info[ch_name]
            data = look.held_rows(self.tracks.full(ch_name))
            changing = ~np.all(np.isclose(data, data[:1], equal_nan=True), axis=0)
            if not changing.any():
                continue
            try:
                params = set(templates.params(mat))
            except Exception:
                continue
            curves = None
            for i, prop in enumerate(meta.get("colors", [])):
                cols = slice(i * 4, i * 4 + 4)
                if not changing[cols].any():
                    continue
                rgb_param, alpha_param = self.MATERIAL_PARAMS.get(prop, (None, None))
                done_here = False
                for pname, comps in ((rgb_param, range(3)), (alpha_param, (3,))):
                    if pname is None or pname not in params:
                        continue
                    socket = templates.param(mat, pname)
                    path = socket.path_from_id() + ".default_value"
                    owner = socket.id_data
                    curves = anim.Curves(owner, f"{owner.name} values (KK2Blender)")
                    for c in comps:
                        index = c if len(comps) > 1 else -1
                        values = data[:, i * 4 + c]
                        if index < 0:
                            curves.curve(path, 0, frames, values, group="Game values")
                        else:
                            curves.curve(path, index, frames, values, group="Game values")
                    keyed += 1
                    done_here = True
                if not done_here:
                    unmatched.add(f"{gname}.{prop}")
        if keyed:
            self.log(f"keyed {keyed} material values")
        if unmatched:
            self.log(f"material values that changed but have no KKBP parameter: {', '.join(sorted(unmatched)[:10])}")

    # --- alpha masks: the top's state and the mask's UV set -----------------------------------------

    def _renderer_names_by_material(self) -> dict:
        """{bundle material Id: leaf names of the game renderers whose meshes use it}."""
        known = self.mapped("meshes")
        out: dict = {}
        for p in self.bundle.passes:
            for mesh in p.meshes:
                names = {mesh.name}
                path = known.get(mesh.id, {}).get("path")
                if path:
                    names.add(path.rsplit("/", 1)[-1])
                for mid in mesh.materials:
                    out.setdefault(mid, set()).update(names)
        return out

    def _kkbp_templates(self):
        import sys
        from . import kkbp_link
        try:
            pkg = kkbp_link.api().__name__.rpartition(".")[0]
        except kkbp_link.KkbpMissing:
            return None
        return sys.modules.get(pkg + ".templates")

    def apply_body_alpha_mask(self):
        """The game cuts the skin and clothes under the top with alpha masks whose flags follow the top's
        clothes state (ChaControl.ChangeAlphaMask: _alpha_a/_alpha_b on the body, the bra's meshes and
        the top's inner meshes; dressed (1, 1), half off (0, 1), off (0, 0)). KKBP always applies the
        dressed rule (Force visibility 2), so with the top half off or off the body and a body-tights
        bra were cut where the top no longer covers them: skin showing through the bra, or the body
        see-through. Force visibility is keyed per frame from the "clothes" channel
        (item_state.force_visibility) on those materials only."""
        from . import item_state
        if "clothes" not in self.tracks:
            return
        clothes = self.tracks.full("clothes")
        flags = item_state.body_mask_flags(clothes)
        if (flags >= 0.5).all():
            return  # dressed on every frame: KKBP's own rule
        templates = self._kkbp_templates()
        if templates is None:
            return
        names = self._renderer_names_by_material()
        ids = {m.id for m in self.bundle.materials
               if item_state.top_masked(getattr(m, "role", None), names.get(m.id, ()))}
        frames = _frames(self.n, self.frame_start)
        done = []
        for mat in {m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials if m}:
            if mat.get(ID) not in ids:
                continue
            try:
                if "force_visibility" not in templates.params(mat):
                    continue
                socket = templates.param(mat, "force_visibility")
            except Exception:
                continue
            if socket.is_output:
                continue
            normal = socket.default_value
            values = item_state.force_visibility(clothes, float(normal))
            socket.default_value = type(normal)(values[0])  # an int socket in KKBP's templates
            if np.any(values != values[0]):
                owner = socket.id_data
                anim.Curves(owner, f"{owner.name} values (KK2Blender)").curve(
                    socket.path_from_id() + ".default_value", 0, frames, values, group="Alpha mask",
                    interpolation="CONSTANT")
            done.append(mat.name)
        if done:
            half = int(((flags[:, 0] < 0.5) & (flags[:, 1] >= 0.5)).sum())
            off = int(((flags[:, 0] < 0.5) & (flags[:, 1] < 0.5)).sum())
            self.log(f"alpha masks follow the top's state ({half} frames half off, {off} off): {', '.join(sorted(done))}")

    ALPHA_UV_NODE = "KK2Blender alpha mask UV"
    ALPHA_UV_MAPPING = "KK2Blender alpha mask UV Scale"

    def apply_alpha_mask_uv(self):
        """A clothing material whose `_AlphaMaskuv` is on samples its alpha mask with the mesh's second UV
        set in the game (a body-tights bra carries the top's bra mask there). KKBP reads every texture
        with the first, so the mask landed on the wrong part of the garment and cut holes where the game
        draws cloth. The mask's image node gets its own UV Map node on the second UV set (through a copy of
        the template's UV Scale mapping); the material's other textures keep the first."""
        from . import item_state
        wanted = {m.id for m in self.bundle.materials
                  if item_state.alpha_mask_uv(getattr(m, "floats", None)) == 1 and _has_alpha_mask(m)}
        if not wanted:
            return
        templates = self._kkbp_templates()
        if templates is None:
            return
        users: dict = {}
        for o in self.ch.parts():
            if o.type != "MESH":
                continue
            for m in o.data.materials:
                if m is not None and m.get(ID) in wanted:
                    users.setdefault(m, []).append(o)
        done, skipped = [], []
        for mat, objs in users.items():
            second = {o.data.uv_layers[1].name if len(o.data.uv_layers) > 1 else None for o in objs}
            if len(second) != 1 or None in second:
                skipped.append(mat.name)
                continue
            try:
                node = templates.texture_node(mat, "alpha_mask")
            except Exception:
                node = None
            if node is not None and _alpha_mask_uv_rewire(node, second.pop(), self.ALPHA_UV_NODE, self.ALPHA_UV_MAPPING):
                done.append(mat.name)
            else:
                skipped.append(mat.name)
        if done:
            self.log(f"alpha masks read with the second UV set (_AlphaMaskuv): {', '.join(sorted(done))}")
        if skipped:
            self.log(f"alpha masks left on the first UV set (no second UV set on every mesh): {', '.join(sorted(skipped))}")

    # --- the scene's toon globals and shadow casting -------------------------------------------

    TOON_GLOBALS = ("ambient", "ambient_strength", "line_width", "line_color_alpha")

    def apply_toon_globals(self, globals_: dict):
        """Studio's global toon values (look.toon_globals: the ambient shadow colour and strength, the line
        width and line colour) on every KKBP material whose template models them, keyed where they
        change, and KKBP's outline thickness scaled by the line width."""
        import sys
        from . import kkbp_link, look
        if not globals_:
            return
        try:
            pkg = kkbp_link.api().__name__.rpartition(".")[0]
        except kkbp_link.KkbpMissing:
            return
        templates = sys.modules.get(pkg + ".templates")
        if templates is None:
            return
        frames = _frames(self.n, self.frame_start)
        done = 0
        for mat in {m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials if m}:
            try:
                params = set(templates.params(mat))
            except Exception:
                continue
            hit = False
            for name in self.TOON_GLOBALS:
                if name not in globals_ or name not in params:
                    continue
                try:
                    socket = templates.param(mat, name)
                except Exception:
                    continue
                values = np.asarray(globals_[name], dtype=np.float64)
                if values.ndim == 2 and not hasattr(socket.default_value, "__len__"):
                    continue
                path = socket.path_from_id() + ".default_value"
                owner = socket.id_data
                if values.ndim == 2:
                    socket.default_value = (*[float(v) for v in values[0, :3]], 1.0)
                    if len(values) == self.n and look.changes(values):
                        c = anim.Curves(owner, f"{owner.name} values (KK2Blender)")
                        for i in range(3):
                            c.curve(path, i, frames, values[:, i], group="Studio globals")
                else:
                    socket.default_value = float(values[0])
                    if len(values) == self.n and look.changes(values):
                        anim.Curves(owner, f"{owner.name} values (KK2Blender)").curve(path, 0, frames, values, group="Studio globals")
                hit = True
            done += hit
        outlines = 0
        if "line_width" in globals_:
            thick = look.outline_thickness(globals_["line_width"])
            for obj in self.ch.parts():
                mod = obj.modifiers.get("Outline Modifier") if obj.type == "MESH" else None
                if mod is None or mod.type != "SOLIDIFY":
                    continue
                mod.thickness = float(thick[0])
                if len(thick) == self.n and look.changes(thick, 1e-8):
                    anim.Curves(obj, f"{obj.name} visibility (KK2Blender)").curve(
                        'modifiers["Outline Modifier"].thickness', 0, frames, thick, group="Outline", eps=1e-8)
                outlines += 1
        self.log(f"Studio's toon globals on {done} materials, outline width on {outlines} parts")

    def apply_shadow_modes(self):
        """Renderer Editor's shadow casting per frame ("shadow:<path>"): an object casts while any of its
        renderers does; a renderer set to shadows only is hidden from the camera but still casts."""
        from . import look
        names = [n for n in self.tracks.names("shadow:")]
        if not names:
            return
        frames = _frames(self.n, self.frame_start)
        keyed = 0
        for obj in self.ch.parts():
            if obj.type != "MESH":
                continue
            paths = [p for p in self.renderer_paths_of(obj) if "shadow:" + p in self.tracks]
            if not paths:
                continue
            casts = np.zeros(self.n, dtype=bool)
            only = np.ones(self.n, dtype=bool)
            for p in paths:
                c, o = look.shadow_modes(self.tracks.full("shadow:" + p)[:, 0])
                casts |= c
                only &= o
            if casts.all() and not only.any():
                continue
            curves = anim.Curves(obj, f"{obj.name} visibility (KK2Blender)")
            obj.visible_shadow = bool(casts[0])
            curves.curve("visible_shadow", 0, frames, casts.astype(float), group="Shadows", interpolation="CONSTANT")
            if only.any():
                obj.visible_camera = not bool(only[0])
                curves.curve("visible_camera", 0, frames, (~only).astype(float), group="Shadows", interpolation="CONSTANT")
            keyed += 1
        if keyed:
            self.log(f"shadow casting keyed on {keyed} objects")

    # --- eyes --------------------------------------------------------------------------------

    def apply_eye_textures(self):
        """The game moves the pupils and highlights by texture offset; KKBP's eye materials take the
        same textures, so each image node of those materials gets a Mapping node keyed the same way."""
        info = self.tracks.header.get("eye_textures", {})
        if not info:
            return
        offsets = {}
        for ch_name, meta in info.items():
            if ch_name not in self.tracks:
                continue
            data = self.tracks.full(ch_name)
            for i, tex in enumerate(meta.get("textures", [])):
                offsets.setdefault(tex, []).append(data[:, i * 4:(i + 1) * 4])
        if not offsets:
            return
        frames = _frames(self.n, self.frame_start)
        side_of_material = {}
        for m in self.bundle.materials:
            if m.role in ("eye_l", "eye_r"):
                side_of_material[m.id] = 0 if m.role == "eye_l" else 1
        for mat in {m for o in self.ch.parts() if o.type == "MESH" for m in o.data.materials if m}:
            side = side_of_material.get(mat.get(ID))
            if side is None or not mat.use_nodes:
                continue
            tex_data = offsets.get("_MainTex", [])
            if len(tex_data) <= side:
                continue
            uv = tex_data[side]
            if np.allclose(np.nan_to_num(uv), np.nan_to_num(uv[0])):
                continue
            nodes, links = mat.node_tree.nodes, mat.node_tree.links
            for img in [n for n in nodes if n.type == "TEX_IMAGE"]:
                mapping = nodes.new("ShaderNodeMapping")
                mapping.label = "KK2Blender eye look"
                coord = nodes.new("ShaderNodeTexCoord")
                links.new(coord.outputs["UV"], mapping.inputs["Vector"])
                links.new(mapping.outputs["Vector"], img.inputs["Vector"])
                curves = anim.Curves(mat.node_tree, f"{mat.name} eye look (KK2Blender)")
                path = f'nodes["{mapping.name}"].inputs["Location"].default_value'
                spath = f'nodes["{mapping.name}"].inputs["Scale"].default_value'
                curves.curve(path, 0, frames, uv[:, 0], group="Eye look")
                curves.curve(path, 1, frames, uv[:, 1], group="Eye look")
                curves.curve(spath, 0, frames, uv[:, 2], group="Eye look")
                curves.curve(spath, 1, frames, uv[:, 3], group="Eye look")
                break


def _has_alpha_mask(material) -> bool:
    return any(getattr(t, "role", None) == "alpha_mask" for t in getattr(material, "textures", None) or ())


def _alpha_mask_uv_rewire(node, uv_name: str, uv_node_name: str, mapping_name: str) -> bool:
    """Feeds an image node from its own UV Map node on `uv_name`, through a copy of the Mapping node that
    fed it (if any). Idempotent. False when the node has no Vector input."""
    tree = node.id_data
    vec = node.inputs.get("Vector")
    if vec is None:
        return False
    upstream = vec.links[0].from_node if vec.is_linked else None
    if upstream is not None and upstream.name == mapping_name:
        uv = upstream.inputs[0].links[0].from_node if upstream.inputs[0].is_linked else None
        if uv is not None and uv.bl_idname == "ShaderNodeUVMap":
            uv.uv_map = uv_name
            return True
    if upstream is not None and upstream.bl_idname == "ShaderNodeUVMap" and upstream.name.startswith(uv_node_name):
        upstream.uv_map = uv_name
        return True
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.name = uv.label = uv_node_name
    uv.uv_map = uv_name
    uv.location = (node.location.x - 400, node.location.y - 200)
    if upstream is not None and upstream.bl_idname == "ShaderNodeMapping":
        mp = tree.nodes.new("ShaderNodeMapping")
        mp.name = mp.label = mapping_name
        mp.vector_type = upstream.vector_type
        for i, sock in enumerate(upstream.inputs):
            if i == 0 or sock.is_linked or not hasattr(sock, "default_value"):
                continue
            mp.inputs[i].default_value = sock.default_value
        mp.location = (node.location.x - 200, node.location.y - 200)
        tree.links.new(uv.outputs["UV"], mp.inputs[0])
        tree.links.new(mp.outputs[0], vec)
    else:
        tree.links.new(uv.outputs["UV"], vec)
    return True


def hide_game_mask(objects, log=print) -> int:
    """Hides the head's o_Mask quad (material m_Mask) through KKBP's Hidden parameter. The game never
    draws it; exports from before exporter 0.1.4 carry it, and Blender drew it as a dark plate over the
    face. Returns how many materials it hid."""
    import sys
    from . import kkbp_link
    from .endfield_classify import is_game_mask
    try:
        pkg = kkbp_link.api().__name__.rpartition(".")[0]
    except kkbp_link.KkbpMissing:
        return 0
    templates = sys.modules.get(pkg + ".templates")
    if templates is None:
        return 0
    done = set()
    for obj in objects:
        if getattr(obj, "type", None) != "MESH":
            continue
        for mat in obj.data.materials:
            if mat is None or mat in done or not is_game_mask(mat.name):
                continue
            try:
                templates.param(mat, "hidden").default_value = 1.0
            except Exception as e:
                log(f"o_Mask quad not hidden on {mat.name}: {e}")
                continue
            done.add(mat)
    if done:
        log(f"hid the game's o_Mask quad ({len(done)} material(s)); it's never drawn in game")
    return len(done)


def apply(ch, bundle, tracks, frame_start, log, export_folder=None, toon_globals=None, character_id=None, extras=None):
    """extras: the import's optional Blender alternatives and enhancements (build.Extras); None or its
    defaults change nothing."""
    bake = CharacterBake(ch, bundle, tracks, frame_start, log)
    arm = ch.armature
    if arm is not None and character_id is not None:
        arm["kk2b_character"] = character_id
    if arm is not None:
        # The baked skeleton is hundreds of bones; drawn in front they bury the character in black.
        arm.show_in_front = False
        arm.data.display_type = "STICK"
        try:
            arm.hide_set(True)
        except RuntimeError:  # not in the view layer
            pass
    try:
        from . import outlines
        outlines.apply(ch, log)
    except Exception as e:  # a look fix; never lose the character over it
        log(f"outlines not fixed: {e}")
    try:
        from . import sorting
        role_of = {m.id: getattr(m, "role", None) for m in getattr(bundle, "materials", None) or []}
        done = sorting.dither_character((m for o in ch.parts() if o.type == "MESH" for m in o.data.materials),
                                        role_of)
        if done:
            log(f"{len(done)} alpha-blended hair/cloth materials now draw dithered (EEVEE sorts blended "
                f"surfaces by object origin; the character's is the armature)")
    except Exception as e:  # a look fix; never lose the character over it
        log(f"blended materials not dithered: {e}")
    bake.apply_bones()
    bake.apply_root()
    bake.apply_face()
    bake.apply_visibility()
    try:
        hide_game_mask(ch.parts(), log)
    except Exception as e:  # a look fix; never lose the character over it
        log(f"o_Mask quad not hidden: {e}")
    bake.apply_outfit_schedule()
    try:
        bake.apply_body_alpha_mask()
    except Exception as e:  # a look fix; never lose the character over it
        log(f"alpha masks not keyed to the top's state: {e}")
    try:
        bake.apply_alpha_mask_uv()
    except Exception as e:  # a look fix; never lose the character over it
        log(f"alpha mask UV set not applied: {e}")
    if export_folder is not None:
        try:
            from . import cloth
            cloth.apply(bake, export_folder, frame_start, simulate=bool(extras and extras.simulate_cloth),
                        exact_subframes=bool(extras and extras.motion_blur))
        except Exception as e:  # cloth is a rare extra; never lose the character over it
            log(f"cloth not applied: {e}")
    try:
        bake.apply_material_values()
    except Exception as e:
        log(f"material values not applied: {e}")
    try:
        bake.apply_toon_globals(toon_globals or {})
    except Exception as e:  # a look match; never lose the character over it
        log(f"Studio's toon globals not applied: {e}")
    try:
        from . import matcap
        matcap.apply_character(ch.parts(), bundle, log)
    except Exception as e:  # a look match; never lose the character over it
        log(f"matcap shaders not drawn: {e}")
    try:
        from . import toon_lights
        toon_lights.apply_character(ch.parts(), bundle, log)
    except Exception as e:  # a look match; never lose the character over it
        log(f"Studio's point lights not wired: {e}")
    try:
        bake.apply_shadow_modes()
    except Exception as e:
        log(f"shadow casting not applied: {e}")
    try:
        bake.apply_eye_textures()
    except Exception as e:  # eye looks are a nicety; never fail the import over them
        log(f"eye look not applied: {e}")
    try:
        # After the cloth caches, so the lift sits between them and the outline shell.
        from . import coplanar
        coplanar.apply(ch.parts(), log)
    except Exception as e:  # a look fix; never lose the character over it
        log(f"coincident cut-out parts not lifted: {e}")
    if arm is not None and extras is not None and extras.simulate_bones and character_id is not None:
        try:
            from . import physics
            physics.bake_bone_physics(arm, frame_start=frame_start, log=log)
        except Exception as e:  # experimental; the recorded bones stay
            log(f"bone physics not simulated: {e}")
