"""The add-on's UI: Import All in File > Import and a KK2Blender tab in the 3D Viewport sidebar."""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import build, framespec, kkbp_link, lighting, render_settings

LIGHTING_ITEMS = [(p.id, p.label, p.description) for p in lighting.PRESETS.values()]
RENDER_ITEMS = [(p.id, p.label, "") for p in render_settings.PRESETS.values()]


class KK2B_OT_import_all(bpy.types.Operator, ImportHelper):
    """Import a scene exported by KK2Blender's Export All: characters, animation, camera, lights"""

    bl_idname = "kk2b.import_all"
    bl_label = "Import All"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".json"
    filter_glob: StringProperty(default="scene.json", options={"HIDDEN"})
    lighting: EnumProperty(name="Lighting", items=LIGHTING_ITEMS, default="studio")
    render: EnumProperty(name="Render", items=RENDER_ITEMS, default="final")
    characters: BoolProperty(name="Characters", default=True, description="Import characters with KKBP")
    map_library: BoolProperty(name="Map from library", default=True,
                              description="Link the map from a kkbp-maps asset library when one has it")
    light_factor: FloatProperty(name="Studio light strength", default=1.0, min=0.0, soft_max=4.0)
    scene_vignette: BoolProperty(name="Scene vignette", default=False,
                                 description="Darken the frame's edges as the scene's vignette effect does "
                                             "(off: left out; Blender's version is much stronger than the game's)")
    subtitle_font: BoolProperty(name="Subtitles with a Blender font", default=False,
                                description="Write Text Plugin subtitles with a Blender font instead of the pictures the "
                                            "Studio plugin drew (use it for exports from Studio plugin 0.1.11-0.1.12, "
                                            "whose subtitle pictures can miss letters)")
    exposure: FloatProperty(name="Scene exposure", default=0.0, soft_min=-3.0, soft_max=2.0, step=25,
                            description="Brightness before the scene's colour grading, in stops (0: as rendered, "
                                        "which matches the game's brightness on the characters)")
    # Blender enhancements (off: the import is unchanged).
    subdivision: BoolProperty(name="Subdivision smoothing", default=False,
                              description="Subdivision Surface on the characters' body, hair and clothes (render only)")
    subdivision_levels: IntProperty(name="Render levels", default=1, min=1, max=2)
    motion_blur: BoolProperty(name="Motion blur", default=False, description="Render motion blur (EEVEE and Cycles)")
    shutter: FloatProperty(name="Shutter", default=0.5, min=0.01, max=2.0, description="Shutter time in frames")
    volumetric_fog: BoolProperty(name="Volumetric fog", default=False,
                                 description="A fog volume in Studio's fog colour, when the scene's fog is on")
    # Experimental Blender alternatives to the game's simulation (off: the recording plays).
    simulate_cloth: BoolProperty(name="Simulate cloth in Blender (experimental)", default=False,
                                 description="Blender Cloth on Unity cloth garments instead of the recorded cache; "
                                             "switchable back from the panel. Press Bake cloth to simulate")
    simulate_bones: BoolProperty(name="Simulate bone physics in Blender (experimental)", default=False,
                                 description="Spring-bone simulation of hair, skirt and other dynamic bone chains "
                                             "instead of the recorded keys; switchable back from the panel")
    simulate_item_bones: BoolProperty(name="Simulate prop bone physics in Blender (experimental)", default=False,
                                      description="Spring-bone simulation of props' dynamic bones, moving their "
                                                  "baked vertices; switchable back from the panel")
    particles: BoolProperty(name="Particle effects (experimental)", default=False,
                            description="Approximate Blender particle systems for Studio's particle effects")

    def draw(self, context):
        layout = self.layout
        for name in ("lighting", "render", "characters", "map_library", "light_factor", "scene_vignette", "exposure", "subtitle_font"):
            layout.prop(self, name)
        box = layout.box()
        box.label(text="Blender enhancements")
        box.prop(self, "subdivision")
        row = box.row()
        row.enabled = self.subdivision
        row.prop(self, "subdivision_levels")
        box.prop(self, "motion_blur")
        row = box.row()
        row.enabled = self.motion_blur
        row.prop(self, "shutter")
        box.prop(self, "volumetric_fog")
        box = layout.box()
        box.label(text="Experimental", icon="EXPERIMENTAL")
        box.prop(self, "simulate_cloth")
        box.prop(self, "simulate_bones")
        box.prop(self, "simulate_item_bones")
        box.prop(self, "particles")

    def execute(self, context):
        try:
            extras = build.Extras(simulate_cloth=self.simulate_cloth, simulate_bones=self.simulate_bones,
                                  simulate_item_bones=self.simulate_item_bones,
                                  particles=self.particles, subdivision=self.subdivision,
                                  subdivision_levels=self.subdivision_levels, motion_blur=self.motion_blur,
                                  shutter=self.shutter, volumetric_fog=self.volumetric_fog,
                                  scene_vignette=self.scene_vignette, exposure=self.exposure,
                                  subtitle_font=self.subtitle_font)
            report = build.import_scene(self.filepath, self.lighting, self.render, self.characters,
                                        self.map_library, self.light_factor, extras=extras)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        for w in report.warnings:
            self.report({"WARNING"}, w)
        context.scene["kk2b_report"] = "\n".join(report.lines + report.warnings)
        self.report({"INFO"}, report.lines[-1] if report.lines else "Imported")
        return {"FINISHED"}


class KK2B_OT_apply_lighting(bpy.types.Operator):
    """Switch the lighting preset"""

    bl_idname = "kk2b.apply_lighting"
    bl_label = "Apply Lighting"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Lighting", items=LIGHTING_ITEMS)

    def execute(self, context):
        studio = [o for o in context.scene.objects if o.type == "LIGHT" and "kk2b_owner" in o]
        lighting.apply(self.preset, context.scene.camera, studio)
        return {"FINISHED"}


class KK2B_OT_apply_render(bpy.types.Operator):
    """Switch the render preset"""

    bl_idname = "kk2b.apply_render"
    bl_label = "Apply Render Preset"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Render", items=RENDER_ITEMS)

    def execute(self, context):
        r = context.scene.render
        render_settings.apply(self.preset, r.resolution_x / max(r.resolution_y, 1))
        return {"FINISHED"}


def render_frame_ranges(scene, spec: str):
    """The scene frames a "render only these frames" list names: frames/times counted from the scene's
    first frame (frame 1 / 0 s = scene.frame_start), as framespec reads them; "A-" runs to frame_end."""
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    off = scene.frame_start - 1
    total = scene.frame_end - off
    return [(a + off, b + off) for a, b in framespec.parse(spec, fps, total)]


class KK2B_OT_render_frames(bpy.types.Operator):
    """Render only the frames listed (e.g. "40-50, 80s-84s") as images to the Output path, the way Render
    Animation writes them; the rest of the animation is left alone. Blender waits until it is done"""

    bl_idname = "kk2b.render_frames"
    bl_label = "Render These Frames"

    def execute(self, context):
        sc = context.scene
        try:
            ranges = render_frame_ranges(sc, sc.kk2b_render_frames)
        except framespec.FrameSpecError as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        if sc.render.image_settings.file_format in {"FFMPEG", "AVI_JPEG", "AVI_RAW"}:
            self.report({"ERROR"}, "Set the Output format to an image (PNG/EXR): a video can't take single frames")
            return {"CANCELLED"}
        keep = sc.frame_start, sc.frame_end, sc.frame_current
        try:
            for a, b in ranges:
                sc.frame_start, sc.frame_end = a, b
                bpy.ops.render.render(animation=True)
        finally:
            sc.frame_start, sc.frame_end = keep[0], keep[1]
            sc.frame_set(keep[2])
        n = framespec.count(ranges)
        self.report({"INFO"}, f"Rendered {n} frame{'s' if n != 1 else ''} ({framespec.text(ranges)}) to {sc.render.filepath}")
        return {"FINISHED"}


class KK2B_PT_panel(bpy.types.Panel):
    bl_label = "KK2Blender"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "KK2Blender"

    def draw(self, context):
        col = self.layout.column()
        col.operator(KK2B_OT_import_all.bl_idname, icon="IMPORT")
        if not kkbp_link.available():
            col.label(text="KKBP isn't enabled: characters can't be imported", icon="ERROR")
        elif not kkbp_link.pillow_ready():
            col.label(text="KKBP can't load Pillow: characters can't be imported", icon="ERROR")
            col.label(text="KK2Blender ships Pillow: reinstall it from its zip and restart Blender")
            if hasattr(bpy.types, "KKBP_OT_install_pillow"):  # KKBP's own download, as a fallback
                col.operator("kkbp.install_pillow", icon="IMPORT")
        col.separator()
        col.label(text="Lighting")
        row = col.row(align=True)
        for p in lighting.PRESETS.values():
            row.operator(KK2B_OT_apply_lighting.bl_idname, text=p.label).preset = p.id
        col.label(text="Render")
        grid = col.grid_flow(columns=2, align=True)
        for p in render_settings.PRESETS.values():
            grid.operator(KK2B_OT_apply_render.bl_idname, text=p.label).preset = p.id
        col.label(text="Render only these frames")
        row = col.row(align=True)
        row.prop(context.scene, "kk2b_render_frames", text="")
        row.operator(KK2B_OT_render_frames.bl_idname, text="Render", icon="RENDER_ANIMATION")
        report = context.scene.get("kk2b_report")
        if report:
            box = col.box()
            for line in report.splitlines()[-8:]:
                box.label(text=line)


def active_character(context):
    """The imported character's armature for the active object (the armature itself, one of its parts,
    a cloth object split from them, or its physics proxy), or None."""
    obj = context.active_object
    if obj is None:
        return None
    if obj.get("kk2b_physics_proxy"):
        obj = bpy.data.objects.get(obj["kk2b_physics_proxy"]) or obj
    if obj.type == "ARMATURE" and obj.get("kk2b_character") is not None:
        return obj
    key = obj.get("kkbp_key")
    for o in bpy.data.objects:
        if o.type == "ARMATURE" and o.get("kk2b_character") is not None:
            if (key is not None and o.get("kkbp_key") == key) or obj.parent == o or \
                    any(m.type == "ARMATURE" and m.object == o for m in getattr(obj, "modifiers", [])):
                return o
    return None


def _selected_cloth(context):
    sel = [o for o in context.selected_objects if o.type == "MESH" and o.get("kk2b_cloth_mode") is not None]
    return sel or None


class KK2B_OT_cloth_mode(bpy.types.Operator):
    """Switch the selected cloth (or all of the active character's cloth) between the game's recorded
    cloth and a Blender Cloth simulation"""

    bl_idname = "kk2b.cloth_mode"
    bl_label = "Cloth Source"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Cloth", items=[("unity", "Unity cache", "Play the game's recorded cloth"),
                                            ("blender", "Blender simulation", "Simulate with Blender Cloth")])

    def execute(self, context):
        from . import physics
        arm = active_character(context)
        if arm is None:
            self.report({"WARNING"}, "Select an imported character")
            return {"CANCELLED"}
        try:
            objs = _selected_cloth(context)
            n = physics.use_blender_cloth(arm, objs, log=lambda t: self.report({"INFO"}, t)) if self.mode == "blender" \
                else physics.use_unity_cloth(arm, objs)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{n} cloth object(s) now use the {'Blender simulation' if self.mode == 'blender' else 'Unity cache'}")
        return {"FINISHED"}


class KK2B_OT_bake_cloth(bpy.types.Operator):
    """Bake the Blender cloth simulation of the selected cloth (or the active character's)"""

    bl_idname = "kk2b.bake_cloth"
    bl_label = "Bake Cloth"

    def execute(self, context):
        from . import physics
        arm = active_character(context)
        objs = _selected_cloth(context) or ([o for o, _, _ in physics.cloth_objects(arm)] if arm else [])
        n = physics.bake_cloth(objs)
        if not n:
            self.report({"WARNING"}, "No Blender cloth to bake: switch the cloth to Blender simulation first")
            return {"CANCELLED"}
        self.report({"INFO"}, f"baked {n} cloth simulation(s)")
        return {"FINISHED"}


class KK2B_OT_bone_physics_bake(bpy.types.Operator):
    """Simulate the active character's hair, skirt and other dynamic bone chains in Blender (from the
    export's chain settings and recorded motion) and play the simulation"""

    bl_idname = "kk2b.bone_physics_bake"
    bl_label = "Simulate Bone Physics"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        from . import physics
        arm = active_character(context)
        if arm is None:
            self.report({"WARNING"}, "Select an imported character")
            return {"CANCELLED"}
        lines = []
        try:
            n = physics.bake_bone_physics(arm, log=lines.append)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        for line in lines[-3:]:
            self.report({"INFO"}, line)
        return {"FINISHED"} if n else {"CANCELLED"}


class KK2B_OT_bone_physics_mode(bpy.types.Operator):
    """Switch the active character's bone chains (or one chain) between the recorded keys and the
    Blender simulation"""

    bl_idname = "kk2b.bone_physics_mode"
    bl_label = "Bone Physics Source"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Bones", items=[("recorded", "Recorded", "Play the game's recorded bones"),
                                            ("blender", "Blender simulation", "Play the Blender simulation")])
    component: StringProperty(name="Chain", default="", description="One chain, or empty for all")

    def execute(self, context):
        from . import physics
        arm = active_character(context)
        if arm is None:
            self.report({"WARNING"}, "Select an imported character")
            return {"CANCELLED"}
        n = physics.set_bone_physics_mode(arm, self.mode, [self.component] if self.component else None)
        if not n:
            self.report({"WARNING"}, "No simulated chains yet: press Simulate Bone Physics first")
            return {"CANCELLED"}
        return {"FINISHED"}


def active_item(context):
    """The prop (its item empty) the active object belongs to."""
    o = context.active_object
    while o is not None:
        if o.type == "EMPTY" and o.get("kk2b_key") is not None:
            return o
        o = o.parent
    return None


class KK2B_OT_item_bone_physics(bpy.types.Operator):
    """Simulate the active prop's dynamic bones in Blender (from the export's chain settings and
    recorded motion), or switch its chains between the recording and the simulation"""

    bl_idname = "kk2b.item_bone_physics"
    bl_label = "Prop Bone Physics"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(name="Action", items=[("simulate", "Simulate", ""), ("recorded", "Recorded", ""),
                                               ("blender", "Blender simulation", "")])
    component: StringProperty(name="Chain", default="", description="One chain, or empty for all")

    def execute(self, context):
        from . import physics
        item = active_item(context)
        if item is None:
            self.report({"WARNING"}, "Select an imported prop")
            return {"CANCELLED"}
        lines = []
        comps = [self.component] if self.component else None
        try:
            if self.action == "simulate":
                n = physics.bake_item_bone_physics(item, comps, log=lines.append)
            else:
                n = physics.set_item_bone_physics_mode(item, self.action, comps, log=lines.append)
        except Exception as e:
            self.report({"ERROR"}, str(e))
            return {"CANCELLED"}
        for line in lines[-3:]:
            self.report({"INFO"}, line)
        return {"FINISHED"} if n else {"CANCELLED"}


class KK2B_OT_particles(bpy.types.Operator):
    """Build Studio's particle effects as approximate Blender particle systems, or show or hide them"""

    bl_idname = "kk2b.particles"
    bl_label = "Particle Effects"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(items=[("build", "Build", ""), ("show", "Show", ""), ("hide", "Hide", "")])

    def execute(self, context):
        from . import particles, scenefile
        if self.action == "build":
            path = context.scene.get("kk2b_folder")
            if not path:
                self.report({"WARNING"}, "Import a scene first")
                return {"CANCELLED"}
            lines = []
            made = particles.build(scenefile.open_folder(path), context.scene.frame_start, lines.append)
            for line in lines:
                self.report({"INFO"}, line)
            return {"FINISHED"} if made else {"CANCELLED"}
        objs = [o for o in context.selected_objects if o.get(particles.SOURCE)] or particles.emitters()
        particles.set_visible(objs, self.action == "show")
        return {"FINISHED"}


class KK2B_OT_subdivision(bpy.types.Operator):
    """Add (or remove) render-time subdivision smoothing on the characters' body, hair and clothes"""

    bl_idname = "kk2b.subdivision"
    bl_label = "Subdivision Smoothing"
    bl_options = {"REGISTER", "UNDO"}

    levels: IntProperty(name="Render levels", default=1, min=1, max=2)
    remove: BoolProperty(default=False)

    def execute(self, context):
        from . import enhance
        if self.remove:
            enhance.remove_subdivision()
        else:
            n = enhance.add_subdivision(enhance.character_meshes(), self.levels)
            self.report({"INFO"}, f"{n} mesh(es) smoothed")
        return {"FINISHED"}


class KK2B_OT_motion_blur(bpy.types.Operator):
    """Turn render motion blur on or off"""

    bl_idname = "kk2b.motion_blur"
    bl_label = "Motion Blur"
    bl_options = {"REGISTER", "UNDO"}

    on: BoolProperty(default=True)
    shutter: FloatProperty(name="Shutter", default=0.5, min=0.01, max=2.0)

    def execute(self, context):
        from . import enhance
        enhance.set_motion_blur(self.on, self.shutter)
        return {"FINISHED"}


class KK2B_OT_volumetric_fog(bpy.types.Operator):
    """Add (or remove) a fog volume matching Studio's fog"""

    bl_idname = "kk2b.volumetric_fog"
    bl_label = "Volumetric Fog"
    bl_options = {"REGISTER", "UNDO"}

    remove: BoolProperty(default=False)

    def execute(self, context):
        from . import enhance, scenefile
        if self.remove:
            enhance.remove_volumetric_fog()
            return {"FINISHED"}
        path = context.scene.get("kk2b_folder")
        if not path:
            self.report({"WARNING"}, "Import a scene first")
            return {"CANCELLED"}
        lines = []
        obj = enhance.add_volumetric_fog(scenefile.open_folder(path), context.scene.frame_start, lines.append)
        for line in lines:
            self.report({"INFO"}, line)
        return {"FINISHED"} if obj else {"CANCELLED"}


class KK2B_PT_enhancements(bpy.types.Panel):
    bl_label = "Blender enhancements"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "KK2Blender"
    bl_parent_id = "KK2B_PT_panel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        col = self.layout.column(align=True)
        row = col.row(align=True)
        row.operator(KK2B_OT_subdivision.bl_idname, text="Subdivision 1").levels = 1
        row.operator(KK2B_OT_subdivision.bl_idname, text="2").levels = 2
        row.operator(KK2B_OT_subdivision.bl_idname, text="", icon="X").remove = True
        r = context.scene.render
        row = col.row(align=True)
        op = row.operator(KK2B_OT_motion_blur.bl_idname, text="Motion blur " + ("on" if r.use_motion_blur else "off"),
                          depress=r.use_motion_blur)
        op.on, op.shutter = not r.use_motion_blur, r.motion_blur_shutter
        row.prop(r, "motion_blur_shutter", text="Shutter")
        row = col.row(align=True)
        row.operator(KK2B_OT_volumetric_fog.bl_idname, text="Volumetric fog")
        row.operator(KK2B_OT_volumetric_fog.bl_idname, text="", icon="X").remove = True


class KK2B_PT_physics(bpy.types.Panel):
    bl_label = "Experimental physics"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "KK2Blender"
    bl_parent_id = "KK2B_PT_panel"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        from . import physics
        col = self.layout.column(align=True)
        arm = active_character(context)
        if arm is None:
            col.label(text="Select an imported character")
        else:
            col.label(text=f"Character: {arm.name}")
            col.label(text="Cloth")
            row = col.row(align=True)
            row.operator(KK2B_OT_cloth_mode.bl_idname, text="Unity cache").mode = "unity"
            row.operator(KK2B_OT_cloth_mode.bl_idname, text="Blender").mode = "blender"
            row.operator(KK2B_OT_bake_cloth.bl_idname, text="Bake cloth", icon="PHYSICS")
            col.label(text="Bone physics")
            row = col.row(align=True)
            row.operator(KK2B_OT_bone_physics_mode.bl_idname, text="Recorded").mode = "recorded"
            row.operator(KK2B_OT_bone_physics_mode.bl_idname, text="Blender").mode = "blender"
            row.operator(KK2B_OT_bone_physics_bake.bl_idname, text="Simulate", icon="PHYSICS")
            for key, rec in list(physics.chains(arm).items())[:24]:
                row = col.row(align=True)
                row.label(text=key.split(":", 1)[-1].split("/")[-1], icon="CHECKBOX_HLT" if rec.get("mode") == "blender" else "CHECKBOX_DEHLT")
                op = row.operator(KK2B_OT_bone_physics_mode.bl_idname, text="Rec.")
                op.mode, op.component = "recorded", key
                op = row.operator(KK2B_OT_bone_physics_mode.bl_idname, text="Sim")
                op.mode, op.component = "blender", key
        col.separator()
        item = active_item(context)
        col.label(text=f"Prop bone physics: {item.name}" if item else "Prop bone physics (select a prop)")
        if item is not None:
            row = col.row(align=True)
            row.operator(KK2B_OT_item_bone_physics.bl_idname, text="Recorded").action = "recorded"
            row.operator(KK2B_OT_item_bone_physics.bl_idname, text="Blender").action = "blender"
            row.operator(KK2B_OT_item_bone_physics.bl_idname, text="Simulate", icon="PHYSICS").action = "simulate"
            for key, rec in list(physics.item_chain_state(item).items())[:24]:
                row = col.row(align=True)
                row.label(text=key.split(":dynbone:", 1)[-1].split("/")[-1] or key,
                          icon="CHECKBOX_HLT" if rec.get("mode") == "blender" else "CHECKBOX_DEHLT")
                op = row.operator(KK2B_OT_item_bone_physics.bl_idname, text="Rec.")
                op.action, op.component = "recorded", key
                op = row.operator(KK2B_OT_item_bone_physics.bl_idname, text="Sim")
                op.action, op.component = "blender", key
        col.separator()
        col.label(text="Particle effects")
        row = col.row(align=True)
        row.operator(KK2B_OT_particles.bl_idname, text="Build").action = "build"
        row.operator(KK2B_OT_particles.bl_idname, text="Show").action = "show"
        row.operator(KK2B_OT_particles.bl_idname, text="Hide").action = "hide"


def menu_import(self, context):
    self.layout.operator(KK2B_OT_import_all.bl_idname, text="KK2Blender scene (scene.json)")


CLASSES = (KK2B_OT_import_all, KK2B_OT_apply_lighting, KK2B_OT_apply_render, KK2B_OT_render_frames, KK2B_OT_cloth_mode, KK2B_OT_bake_cloth,
           KK2B_OT_bone_physics_bake, KK2B_OT_bone_physics_mode, KK2B_OT_item_bone_physics, KK2B_OT_particles, KK2B_OT_subdivision,
           KK2B_OT_motion_blur, KK2B_OT_volumetric_fog, KK2B_PT_panel, KK2B_PT_enhancements, KK2B_PT_physics)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.kk2b_render_frames = StringProperty(
        name="Frames", default="",
        description='Frames or times to render, e.g. "40-50, 120" or "80s-84s, 1:30-1:32" (frame 1 / 0 s = the '
                    'first frame of the scene; "A-" = to the end)')
    bpy.types.TOPBAR_MT_file_import.append(menu_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    if hasattr(bpy.types.Scene, "kk2b_render_frames"):
        del bpy.types.Scene.kk2b_render_frames
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
