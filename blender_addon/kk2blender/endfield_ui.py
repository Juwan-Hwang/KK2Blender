"""Endfield look: its settings (saved with the .blend), operators and the sidebar panel."""

from __future__ import annotations

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       PointerProperty, StringProperty)

from . import endfield as ef
from . import endfield_classify as cls
from . import endfield_math as em

KIND_ITEMS = [("AUTO", "Automatic", "Classified from the card's own data")] + [
    (k.upper(), cls.KIND_LABELS[k], "") for k in cls.KINDS]
def _push(self, context):
    if bpy.data.node_groups.get(ef.SETTINGS) is not None:
        ef.push_settings(context.scene)


def _rekey(self, context):
    sun = bpy.data.objects.get(ef.SUN)
    if bpy.data.node_groups.get(ef.SETTINGS) is not None:
        ef.drive_key(context.scene.camera, self.key_bias_x, self.key_bias_y, sun)


def _sun(self, context):
    sun = bpy.data.objects.get(ef.SUN)
    if sun is not None:
        import math
        sun.data.energy = self.sun_strength
        sun.data.angle = math.radians(self.floor_shadow_softness)


def _skin(self, context):
    if bpy.data.node_groups.get(ef.LIGHT) is not None:
        ef.set_skin_tone(context.scene, tuple(self.skin_target) if self.skin_target_set else None, self.skin_tone_on)


class TextureSlots:
    """The override textures (the user's own files, never shipped): per material or per kind. Empty:
    the file the kind's Talos profile names, found in the Talos folder."""

    ramp_path: StringProperty(name="Ramp", subtype="FILE_PATH",
                              description="Diffuse ramp (_RD contract: N x 1, RGB terminator colour, A lit amount, raw data)")
    sdf_path: StringProperty(name="Face SDF", subtype="FILE_PATH",
                             description="Face SDF (_SDF contract: R and G distances, in the face UVs, drawn for a light "
                                         "on the head's right)")
    facemask_path: StringProperty(name="Face mask", subtype="FILE_PATH",
                                  description="Face mask (_cm_M contract: R edge tint, G keeps plain N.L, B edge scale)")
    lut_path: StringProperty(name="Shadow LUT", subtype="FILE_PATH",
                             description="Shadow colour LUT (_lut_D contract: 1024 x 32 strip, sRGB in, colour out)")
    matcap_path: StringProperty(name="Matcap", subtype="FILE_PATH",
                                description="Eye matcap (RGB plus A) on the view-space normal")
    spec_ramp_path: StringProperty(name="Specular ramp", subtype="FILE_PATH",
                                   description="Specular ramp (_RS contract: u the highlight over its peak, v roughness x "
                                               "(1 - metallic); RGB tints the key specular, raw data)")


class KK2B_EndfieldMaterial(TextureSlots, bpy.types.PropertyGroup):
    kind: EnumProperty(name="Kind", items=KIND_ITEMS, default="AUTO")


class KK2B_EndfieldClassTextures(TextureSlots, bpy.types.PropertyGroup):
    kind: EnumProperty(name="Kind", items=KIND_ITEMS[1:], default="CLOTH")


_R = em.rig()
RIG_ITEMS = [(rid, name, f"Talos light rig and character page '{rid}'") for rid, name in em.rig_ids()]


def _rig_changed(self, context):
    r = em.rig(self.rig)
    self.key_radiance, self.direct_mul, self.env_mul = r["KeyRadiance"], r["DirectMul"], r["EnvMul"]
    self.env_shadow_mul, self.ambient, self.range_bias = r["EnvShadowMul"], r["Ambient"], r["RangeBias"]
    self.cloth_ambient, self.skin_ambient, self.skin_main = r["Cloth"][:3], r["Skin"][:3], r["SkinMain"][:3]
    self.key_bias_x, self.key_bias_y = r["BiasX"], r["BiasY"]


class KK2B_EndfieldSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Endfield look", default=False)
    strength: FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0, update=_push,
                            description="Blend between KKBP's own colours (0) and the Endfield look (1)")
    talos_dir: StringProperty(name="Talos folder", subtype="DIR_PATH",
                              description="Your Talos Shader install (game folder, BepInEx/plugins/EndFieldStudio or the "
                                          "unpacked texture pack): its ramps, face SDF, LUTs and grade LUT are read from "
                                          "here. Empty: built-in fallbacks")
    rig: EnumProperty(name="Light rig", items=RIG_ITEMS, default=em.data()["default_rig"], update=_rig_changed,
                      description="Talos's light rig preset (and its character page lights)")
    # the rig's values [Talos RigValues], editable
    key_radiance: FloatProperty(name="Key radiance", default=_R["KeyRadiance"], min=0.0, soft_max=4.0, update=_push)
    direct_mul: FloatProperty(name="Direct", default=_R["DirectMul"], min=0.0, soft_max=3.0, update=_push)
    env_mul: FloatProperty(name="Shadow intensity", default=_R["EnvMul"], min=0.0, soft_max=2.0, update=_push)
    env_shadow_mul: FloatProperty(name="Ambient in shadow", default=_R["EnvShadowMul"], min=0.0, soft_max=2.0, update=_push,
                                  description="_AmbientMul: only used with self-shadow, which Talos leaves off")
    ambient: FloatProperty(name="Ambient", default=_R["Ambient"], min=0.0, soft_max=1.5, update=_push)
    range_bias: FloatProperty(name="Range bias", default=_R["RangeBias"], min=-1.0, max=1.0, update=_push,
                              description="Added to N.L before the ramp: grows or shrinks the lit side")
    cloth_ambient: FloatVectorProperty(name="Ambient colour", subtype="COLOR", size=3, min=0.0, max=1.0,
                                       default=_R["Cloth"][:3], update=_push)
    skin_ambient: FloatVectorProperty(name="Skin ambient colour", subtype="COLOR", size=3, min=0.0, max=1.0,
                                      default=_R["Skin"][:3], update=_push)
    skin_main: FloatVectorProperty(name="Skin light colour", subtype="COLOR", size=3, min=0.0, max=1.0,
                                   default=_R["SkinMain"][:3], update=_push)
    key_bias_x: FloatProperty(name="Key elevation floor", default=_R["BiasX"], min=0.0, max=89.0, update=_rekey)
    key_bias_y: FloatProperty(name="Key yaw", default=_R["BiasY"], min=-180.0, max=180.0, update=_rekey)
    spec_strength: FloatProperty(name="Specular", default=1.0, min=0.0, soft_max=3.0, update=_push,
                                 description="Times Talos's _SpecularMul")
    page_lights: BoolProperty(name="Character page lights", default=True, update=_push,
                              description="The rig's character page lights (rim, fog, point, spec) around the first character")
    # features
    face_shading: BoolProperty(name="Head axes from the head bone", default=True,
                               description="The face SDF, the skin edge tint and the hair band read the head's axes")
    through_bangs: BoolProperty(name="Eyes and brows through bangs", default=True,
                                 description="Geometry-node copies of the eye and brow faces moved toward the camera and "
                                             "faded, so they draw over the bangs (Talos draws them with a stencil)")
    through_opacity: FloatProperty(name="Through opacity", default=0.75, min=0.0, max=1.0, update=_push)
    through_distance: FloatProperty(name="Through distance", default=0.03, min=0.0, soft_max=0.1,
                                    description="How far toward the camera the copies move (for a 1.6 m character)")
    outline_scale: FloatProperty(name="Outline width", default=float(em.data()["config"].get("Outline/Outline width scale", 1.0)),
                                 min=0.0, soft_max=3.0)
    lighting: BoolProperty(name="Key light and world", default=True)
    page_camera: BoolProperty(name="Character page camera", default=False)
    sun_strength: FloatProperty(name="Key sun strength", default=3.0, min=0.0, soft_max=10.0, update=_sun,
                                description="The sun only casts the floor shadow; the characters are shaded by the layer")
    floor_shadow_softness: FloatProperty(name="Floor shadow softness", default=1.0, min=0.0, max=20.0, update=_sun,
                                         description="The key sun's angle in degrees")
    stage: BoolProperty(name="Display stage", default=True)
    floor_reflection: FloatProperty(name="Floor reflection", default=0.0, min=0.0, max=1.0)
    grading: BoolProperty(name="Colour grade", default=bool(em.data()["config"].get("One-click/Enable grading", True)),
                          update=_push)
    grade_exposure: FloatProperty(name="Exposure", default=float(em.data()["config"].get("Grading/Exposure", 1.0)),
                                  min=0.0, soft_max=4.0, update=_push)
    skin_tone_on: BoolProperty(name="Skin tone match", default=False, update=_skin)
    skin_target_set: BoolProperty(name="Use target colour", default=False, update=_skin,
                                  description="Off: the card's own skin colour (no change)")
    skin_target: FloatVectorProperty(name="Skin target", subtype="COLOR", size=3, min=0.0, max=1.0,
                                     default=(0.83, 0.64, 0.56), update=_skin)
    class_textures: CollectionProperty(type=KK2B_EndfieldClassTextures)
    class_kind: EnumProperty(name="Kind", items=KIND_ITEMS[1:], default="FACE")


class KK2B_OT_endfield_apply(bpy.types.Operator):
    """Apply the Endfield look to every KKBP character in the scene (again: replaces, never stacks)"""

    bl_idname = "kk2b.endfield_apply"
    bl_label = "Apply Endfield Look"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        lines = ef.apply(context.scene)
        context.scene.kk2b_endfield.enabled = True
        self.report({"INFO"}, lines[0] if lines else "Applied")
        return {"FINISHED"}


class KK2B_OT_endfield_remove(bpy.types.Operator):
    """Remove the Endfield look: KKBP's materials, lights and compositor as they were"""

    bl_idname = "kk2b.endfield_remove"
    bl_label = "Remove"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ef.remove(context.scene)
        context.scene.kk2b_endfield.enabled = False
        return {"FINISHED"}


class KK2B_OT_endfield_stage(bpy.types.Operator):
    """Add the display stage at the world origin, with or without characters"""

    bl_idname = "kk2b.endfield_stage"
    bl_label = "Add Stage at Origin"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = context.scene.kk2b_endfield
        ef.stage(context.scene, (0.0, 0.0), 1.0, 0.0, st.floor_reflection)
        return {"FINISHED"}


class KK2B_OT_endfield_camera(bpy.types.Operator):
    """Place a character page camera framing the characters"""

    bl_idname = "kk2b.endfield_camera"
    bl_label = "Page Camera"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cam = ef.page_camera(context.scene, ef.characters(context.scene))
        if cam is None:
            self.report({"WARNING"}, "No characters to frame")
            return {"CANCELLED"}
        if bpy.data.node_groups.get(ef.SETTINGS) is not None:
            st = context.scene.kk2b_endfield
            ef.drive_key(cam, st.key_bias_x, st.key_bias_y, bpy.data.objects.get(ef.SUN))
        return {"FINISHED"}


class KK2B_OT_endfield_skin_from_card(bpy.types.Operator):
    """Set the skin target to the selected character's own skin colour (from its body texture)"""

    bl_idname = "kk2b.endfield_skin_from_card"
    bl_label = "From Card"

    def execute(self, context):
        for key, objs in ef.characters(context.scene).items():
            mats = {m for o in objs if o.type == "MESH" for m in o.data.materials
                    if m is not None and m.get("kkbp_role") == "body"}
            c = ef.card_skin_colour(mats)
            if c is not None:
                context.scene.kk2b_endfield.skin_target = c
                return {"FINISHED"}
        self.report({"WARNING"}, "No readable body texture")
        return {"CANCELLED"}


def _class_slot(st, kind):
    slot = next((t for t in st.class_textures if t.kind == kind), None)
    if slot is None:
        slot = st.class_textures.add()
        slot.kind = kind
    return slot


def _draw_slots(col, slots, kind):
    col.prop(slots, "ramp_path")
    if kind in ("FACE", "AUTO"):
        col.prop(slots, "sdf_path")
        col.prop(slots, "facemask_path")
    if kind in ("SKIN", "FACE", "MOUTH", "LINE", "AUTO"):
        col.prop(slots, "lut_path")
    if kind in ("EYE", "AUTO"):
        col.prop(slots, "matcap_path")
    if kind in ("CLOTH", "GLOSS", "METAL", "HAIR", "AUTO"):
        col.prop(slots, "spec_ramp_path")


class KK2B_PT_endfield(bpy.types.Panel):
    bl_label = "Endfield Look"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "KK2Blender"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        st = context.scene.kk2b_endfield
        col = self.layout.column()
        row = col.row(align=True)
        row.operator(KK2B_OT_endfield_apply.bl_idname, icon="SHADING_RENDERED")
        row.operator(KK2B_OT_endfield_remove.bl_idname, icon="X")
        col.prop(st, "strength", slider=True)
        col.prop(st, "talos_dir")
        col.prop(st, "rig")
        box = col.box()
        box.label(text="Features (applied on Apply)")
        g = box.grid_flow(columns=2, align=True)
        for p in ("face_shading", "through_bangs", "lighting", "page_lights", "page_camera", "stage", "grading",
                  "skin_tone_on"):
            g.prop(st, p)
        box = col.box()
        box.label(text="Light rig (Talos values)")
        for p in ("key_bias_x", "key_bias_y", "key_radiance", "direct_mul", "env_mul", "ambient", "range_bias",
                  "spec_strength", "sun_strength", "floor_shadow_softness"):
            box.prop(st, p)
        row = box.row()
        row.prop(st, "cloth_ambient")
        row = box.row()
        row.prop(st, "skin_ambient")
        row.prop(st, "skin_main")
        box = col.box()
        box.label(text="Outline, bangs, stage, grade")
        for p in ("outline_scale", "through_opacity", "through_distance", "floor_reflection", "grade_exposure"):
            box.prop(st, p)
        row = box.row(align=True)
        row.operator(KK2B_OT_endfield_stage.bl_idname, icon="MESH_CYLINDER")
        row.operator(KK2B_OT_endfield_camera.bl_idname, icon="CAMERA_DATA")
        box = col.box()
        box.label(text="Skin tone")
        row = box.row(align=True)
        row.prop(st, "skin_target_set")
        row.prop(st, "skin_target", text="")
        row.operator(KK2B_OT_endfield_skin_from_card.bl_idname, text="", icon="EYEDROPPER")
        # per material
        obj = context.object
        mat = obj.active_material if obj is not None else None
        box = col.box()
        box.label(text=f"Material: {mat.name if mat else '-'}")
        if mat is not None:
            box.prop(mat.kk2b_endfield, "kind")
            if mat.get(ef.TAG):
                box.label(text=f"Driven as {cls.KIND_LABELS.get(mat[ef.TAG], mat[ef.TAG])}")
            for grp, name, _lo, _hi in ef.MATERIAL_INPUTS:
                node = mat.node_tree.nodes.get(ef.PREFIX + ("Shade" if grp == ef.SHADE else "Light")) if mat.use_nodes else None
                s = node.inputs.get(name) if node is not None else None
                if s is not None and not s.is_linked:
                    box.prop(s, "default_value", text=name)
            sub = box.box()
            sub.label(text="Own textures (override)")
            _draw_slots(sub.column(), mat.kk2b_endfield, "AUTO")
        box = col.box()
        box.label(text="Textures by kind (override)")
        box.prop(st, "class_kind")
        slot = next((t for t in st.class_textures if t.kind == st.class_kind), None)
        if slot is None:
            box.operator(KK2B_OT_endfield_add_slot.bl_idname, text="Set textures for this kind")
        else:
            _draw_slots(box.column(), slot, st.class_kind)
        report = context.scene.get("kk2b_endfield_report")
        if report:
            box = col.box()
            for line in report.splitlines()[-8:]:
                box.label(text=line[:120])


class KK2B_OT_endfield_add_slot(bpy.types.Operator):
    """Add override texture paths for the chosen kind"""

    bl_idname = "kk2b.endfield_add_slot"
    bl_label = "Add Kind Textures"

    def execute(self, context):
        st = context.scene.kk2b_endfield
        _class_slot(st, st.class_kind)
        return {"FINISHED"}


CLASSES = (KK2B_EndfieldMaterial, KK2B_EndfieldClassTextures, KK2B_EndfieldSettings, KK2B_OT_endfield_apply,
           KK2B_OT_endfield_remove, KK2B_OT_endfield_stage, KK2B_OT_endfield_camera,
           KK2B_OT_endfield_skin_from_card, KK2B_OT_endfield_add_slot, KK2B_PT_endfield)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.kk2b_endfield = PointerProperty(type=KK2B_EndfieldSettings)
    bpy.types.Material.kk2b_endfield = PointerProperty(type=KK2B_EndfieldMaterial)
    ef.register()


def unregister():
    ef.unregister()
    del bpy.types.Material.kk2b_endfield
    del bpy.types.Scene.kk2b_endfield
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
