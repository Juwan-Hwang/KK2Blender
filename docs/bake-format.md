# Export folder format (version 2)

What **Export All** writes and **Import All** reads.

```
kk2b_<yyyyMMdd_HHmmss>/
  scene.json        what is in the scene; written last, with "complete": true
  progress.json     how far the export got, to continue it (0.1.10, see Resuming)
  cards/c00.png     each character's card, saved from Studio
  tracks/c00.sNNN.k2t    per-frame data of character c00, one file per segment (0.1.10; tracks/c00.k2t before)
  tracks/scene.sNNN.k2t  per-frame data of everything else
  tracks/time.sNNN.k2t   the Timeline time of each frame
  meshes/           KKBP bundles of the characters
  props/item_N.glb  each Studio item's meshes and materials, in the item's space
  map/part_NNN.glb  the map's meshes with baked lightmaps (UV1, Unity RGBM); hidden objects too (0.1.8)
  luts/lut_NNN.png  colour LUTs the camera uses (Amplify Color, TwoLut, PPv2), 32 x 1024 strips (0.1.8)
  background/       sky_NNN.png (the skybox, equirectangular) and the background pictures (0.1.8)
  audio/clip_NNN.*  every sound that plays during the clip, as WAV (or the outside-audio file as is) (0.1.8)
  particles/tex_NNN.png  textures of the particle systems on items and the map (0.1.10)
  texts/text_NNN.png     each Text Plugin subtitle drawn once with the game's font: white coverage, straight alpha (0.1.11)
```

Exporter 0.1.10 writes format 2: segmented tracks in track format 2. Add-on 0.1.12 reads formats 1
and 2; older add-ons refuse format 2 (scene.json `version` 2).

## Space

Everything is in Unity's space: left-handed, +Y up, game units. A matrix is the top three rows of
a 4x4 transform, row-major (12 floats). The add-on converts with one rule (`space.py`): a Unity
vector (x, y, z) is Blender (-x, -z, y), and a matrix M becomes C M Cᵀ.

## Track files (.k2t)

Format 2 (`K2T2`, exporter 0.1.10):

```
"K2T2"                     4 bytes
version                    u32 little-endian (2)
header offset              u64 little-endian: where the header starts; 0 while the file is being written
data                       the channels' data, each starting on a 4-byte boundary
header                     UTF-8 JSON, from the header offset to the end of the file
```

A file is written as `<name>.part` and renamed when whole, and its header offset is filled in last,
so a file cut short (a crash, a full disk) is never taken for a finished one.

Format 1 (`K2T1`, exporter 0.1.9 and older): magic, u32 header length (a multiple of 4), the header,
then raw float32 channel data. The add-on still reads it.

The header holds `k2t_version`, `frame_count`, `channels`, `segment` (segmented tracks) and the
subject's own fields. A channel is

| Field | Meaning |
| --- | --- |
| `name` | what it records, see below |
| `kind` | the record layout (`matrix`, `bool`, `weights`, …) |
| `width` | floats per record |
| `start` | first frame (of this file) with a record |
| `count` | records from `start` |
| `constant` | every record is bit-identical (so 0.0 and -0.0, or NaNs with different payloads, differ); only one is stored |
| `encoding` | `raw` (float32 little-endian) or `xor4` (format 2) |
| `offset` | byte offset of its data from the start of the data (format 2: from byte 16) |
| `size` | bytes of its data (format 2) |

Frames outside `start .. start + count - 1` have no record, and frames inside where the object didn't
exist (an outfit rebuilt) hold NaN (the bits of .NET's `float.NaN`, 0xFFC00000).

Every encoding is lossless: the reader restores each float's exact bits.

`xor4` holds the records in chunks (about 1 MB of floats each), each:

```
u32 records n, u32 mode
mode 0: n x width float32, as they are
mode 1: u32 byte count of each of the 4 planes (low byte first), then for each plane a bitmap of its
        nonzero bytes (bit v % 8 of byte v / 8 for value v; values are the records' floats in order,
        n x width) followed by those nonzero bytes
```

In mode 1 a value is the float's bits XOR the bits of the same component in the record before (zero
before the channel's first record in the file, the last record of the previous chunk after it). The
writer uses mode 0 for a chunk when that is smaller. A constant channel's one record is raw.

Constant channels are found while recording (the first record is kept, and the channel only starts
storing records when one differs), so a channel that never changes never reaches memory or the
scratch file.

### Segments

From 0.1.10 the bake is written in segments of `bake.segments.frames` frames (the exporter's
"Segment length", 30 s): `tracks/<subject>.sNNN.k2t` is a complete track file of its segment's frames,
with header `segment`: `index`, `first_frame`, `frames`. scene.json lists each subject's segment files
in order (`characters[].tracks`, `bake.tracks.scene`, `bake.tracks.time` are lists; a string is one
format 1 or 2 file). Joining them:

- a channel exists from the first segment that has it (its `start` there, plus the segment's first frame);
- a segment without a channel that an earlier segment had wrote nothing for it (the object was gone),
  and its frames read as padding NaN (0xFFC00000), exactly what one file of the same recording holds;
- channel widths never change between segments;
- the header is the segments' headers merged: later values win, and dictionaries (`renderers`,
  `materials`, `lights`, `cloth`, …) are merged key by key, since each segment may only list what it saw
  first.

Joined segments read bit for bit like one file of the same recording (tests: C# `TrackSetTests`,
Python `test_k2t_v2_0_1_12.py`).

### Resuming

`progress.json`: `format` `kk2blender-progress`, `key` and `key_hash` (the scene file Studio loaded,
the characters and items in it, the map, frame count, duration, fps, settle time, segment length and
every export setting), `segments_done`, `props` (item key: glb) and `prop_notes`, `map_parts`,
`coordinates` (outfits worn so far per character), `audio`, `effects` (clips, sources, LUTs, skyboxes,
pictures already written, with stable keys), `complete`.

Export All looks for the newest `kk2b_*` folder without scene.json whose progress has the same key
hash (only for Timeline scenes, whose time can be set). It checks each finished segment (every
subject's file whole, with the right frames), keeps props, map files and audio, carries on the
channel names and widths, the texture lists of material channels and the numbering of lights, audio
sources, clips, LUTs, skyboxes and pictures (matched by path and name), holds the scene at the resume
time while physics settles, plays a pre-roll ("Resume pre-roll", 2 s) without recording, and records
from the first missing frame. Studio animations that Timeline doesn't drive restart at the resume
point; diagnostics note when an export was continued.

Free space is checked before an export starts (1 GB) and after each segment against the average size
of the segments written times the segments left (plus a quarter); when the rest won't fit, the export
stops with a message saying what is needed and can be continued after freeing space.

### Character tracks (`tracks/cNN.k2t`)

| Channel | Width | Record |
| --- | --- | --- |
| `root` | 12 | character root, world matrix |
| `visible` | 1 | the character shows |
| `bone:<path>` | 12 | every transform below the root, root-relative matrix (with scale) |
| `vis:<path>` | 1 | a renderer draws (1) or not (0) |
| `shape:<path>` | n | blend shape weights of a skinned renderer, 0..100 |
| `face:eyes`, `face:mouth`, `face:eyebrow` | 2 × patterns | per pattern: open weight, closed weight (0..1) |
| `eyetex:<i>` | 4 × textures | eye-look texture offset x, y and scale x, y per texture |
| `status` | 12 | see `status_layout`: coordinate, blush, tears level, skin gloss, nipple, eyes open max, mouth open max, eye set, mouth pattern, eyebrow pattern, eye look, neck look |
| `clothes` | 8 | clothing state per slot (0 on, 1 and 2 partly off, 3 off) |
| `acc_show` | 20 | accessory shown per slot |
| `mat:<path>:<slot>` | varies | the material values the game changes: colours (4), floats (1), vectors (4), textures (name index, offset xy, scale xy), in the order the header's `materials` entry lists |
| `cloth:<path>` | 3 × vertices | Unity Cloth vertex positions, local to the cloth renderer (0.1.10: only with "Record Unity cloth vertices", on by default; scene.json `bake.cloth_vertices`) |
| `shadow:<path>` (0.1.8) | 1 | the renderer's shadow mode: cast mode (0 off, 1 on, 2 two-sided, 3 shadows only) + 4 when it receives shadows (Renderer Editor switches these) |

`<path>` is the transform's path below the character root, names joined by `/`; a second sibling
with the same path gets `#2`. Header fields: `renderers` (per path: renderer name, owner such as
`clothes:0` or `accessory:3`, mesh name, blend shape names, material names), `face` (pattern counts),
`eye_textures` (which renderer, material and texture names), `eyesets` (id, name, eye pattern, gag),
and from 0.1.10 the physics settings below (`cloth`, `dynamic_bones`).

### Physics and particle settings (0.1.10)

Static settings, read once per component, for the add-on's experimental Blender alternatives; the
bake still records the game's result. Each segment header lists the entries first seen in it.

`cloth` (character header), per `cloth:<path>`: `vertex_count`, `max_distance` and
`collision_sphere_distance` per Unity vertex (Cloth.coefficients; max distance 0 is fixed, 3.4e38
free), `stretching_stiffness`, `bending_stiffness`, `damping`, `friction`, `use_gravity`,
`external_acceleration`, `random_acceleration`, `world_velocity_scale`, `world_acceleration_scale`,
`sleep_threshold`, `capsule_colliders` (transform, center, radius, height, direction 0/1/2) and
`sphere_colliders` (pairs `first`/`second`: transform, center, radius).

`dynamic_bones` (character header: `dynbone:<component path>`; scene header:
`item:<key>:dynbone:<path>`, used by the add-on's prop bone simulation from 0.1.29). Studio
0.1.10-0.1.13 wrote this dictionary empty: the particles and weight are private fields, which the
game's Mono refused to let the plugin read (FieldAccessException on `m_Particles`), and the first
failure dropped every component; 0.1.14 reads them by reflection and leaves out (null) only a
component that still can't be read. Entries: `type` (DynamicBone, DynamicBone_Ver01, DynamicBone_Ver02),
`component`, `root`, `enabled`, `weight`, `gravity`, `force`, `end_length`, `end_offset`,
`freeze_axis`, `pattern` (Ver02), `colliders` (transform, center, radius, height, direction, bound,
enabled) and `particles` as the component resolved them (distribution curves applied): `transform`
(null for a virtual end particle), `parent` (index, -1 for a root), `damping`, `elasticity`,
`stiffness`, `inert`, `radius`, `end_offset` (end particles), `init_local_position`,
`init_local_rotation` (x, y, z, w), `init_local_scale`, `child_count`. Transforms are bone paths
(`world:<path>` outside the character).

`particles` (scene header), per `particles:item:<key>:<path>` or `particles:map:<path>`: `name`,
`owner`, `transform`, `duration`, `loop`, `prewarm`, `start_delay`, `start_lifetime`, `start_speed`,
`start_size`, `start_rotation`, `gravity_modifier` (curves: `mode` constant/twoconstants/curve/twocurves
with `value`, `min`/`max` or `multiplier` and `curve` keys [time, value]), `start_color` (gradients:
`mode` color/twocolors/gradient/twogradients, colours RGBA, gradient `colors` [t, r, g, b] and
`alphas` [t, a]), `simulation_space`, `simulation_speed`, `scaling_mode`, `max_particles`, `emission`
(`enabled`, `rate_over_time`, `rate_over_distance`, `bursts`), `shape` (`type`, `radius`, `angle`,
`arc`, `box`, `length`, `random_direction`), `color_over_lifetime`, `size_over_lifetime`,
`velocity_over_lifetime`, `renderer` (`render_mode`, `material`, `shader`, `texture`, `color`,
`blend` add/alpha) and `texture_file`.

### Scene tracks (`tracks/scene.k2t`)

| Channel | Width | Record |
| --- | --- | --- |
| `camera` | 17 | world matrix, vertical FOV (degrees), near, far, orthographic, orthographic size |
| `camera_target` | 4 | the point Studio's camera orbits (x, y, z) and the distance to it (depth of field focus) |
| `studiocam:<key>` | 14 | a camera object placed in Studio: world matrix, shown, active |
| `item:<key>` | 14 (13 before 0.1.6) | Studio item world matrix, shown, item Alpha (Studio slider or Timeline; fades only the item's alpha renderers, whose glb materials carry `extras.kk2b_item_alpha`) |
| `item:<key>:bone:<path>` | 12 | bones of animated or skinned items, item-relative |
| `item:<key>:vis` (0.1.7) | renderers | per renderer below the item (`GetComponentsInChildren<Renderer>(true)` order): `enabled` and its GameObject active. The prop's glb marks each mesh node with `extras.kk2b_renderer` (that index) and `extras.kk2b_active` (shown at export) |
| `item:<key>:mat` (0.1.7) | 43 | the item's Studio look: `color[0..7]` RGBA (32), emission RGBA, emission power, light cancel, line colour RGBA, line width |
| `item:<key>:shadow` (0.1.8) | renderers | per renderer (same order as `:vis`): shadow mode, as `shadow:<path>` of characters |
| `mat:item:<key>:<renderer>:<slot>` (0.1.8) | varies | every material value the game, Studio or Material Editor changes, per renderer index and material slot; header `materials` gives the material name and the `colors` (4 each), `floats` (1), `vectors` (4), `textures` (5: name index, offset xy, scale xy) in record order |
| `map:<n>:vis` (0.1.7) | renderers | per renderer of exported map part `n` (scene.json `map.parts[n].vis_track`), as for items; from 0.1.8 includes the objects hidden at export (glb `kk2b_active` false) |
| `effects` (0.1.8) | 53 | the camera's look per frame, read from the components that draw it (so TwoLut, Timeline and plugins are in it); columns in header `effects_layout`: `ace_lut`, `ace_lut_blend` (index in scene.json `look.luts`, -1 none), `ace_blend`, `ace_exposure`; bloom, vignette, DOF, fog settings; `sun_shafts_on`, sun colour, threshold, viewport position (`sun_x/y/z`), intensity, blur and max radius; `shadow_on`; `ambient_shadow_r/g/b/a`; `line_width`, `line_color_a`; `ambient_r/g/b` (Unity's ambient); `map_sun`, `map_option`; `clear_flags` (Unity's: 1 skybox, 2 colour), `bg_r/g/b`, `bg_image` (index in `look.background_images`), `skybox` (index in `look.skyboxes`); `ao_on` |
| `audio:<n>` (0.1.8) | 9 | one AudioSource that plays at some point: playing, clip (index in scene.json `audio.clips`), clip time (s), volume, pitch, loop, mute, spatial blend, gain at the listener; header `audio_layout`, `audio` (source name, path, mixer group). Game audio runs in real time while the bake runs slower: use when a clip starts, stops, restarts or changes, not the clip time |
| `folder:<key>` | 13 | Studio folder world matrix, shown |
| `folder:<key>:text` (0.1.11) | 5 | a Text Plugin text's TextMesh: shown (1/0; the plugin toggles the text, not its folder), colour drawn (r, g, b, a) |
| `light:<n>` | 20 | world matrix, RGB, intensity, range, spot angle, enabled, shadow strength |
| `map` | 13 | map root world matrix, shown |
| `particles:item:<key>:<path>`, `particles:map:<path>` (0.1.10) | 15 | a particle system's world matrix, emitting (playing and emitting), live particle count, shown; header `emitter_layout`, settings in `particles` |

Header `lights` says each light's name, type, owner (`studio_light`, `camera` for Studio's
character light, `map`, `other`) and Studio key. Every track is sampled at the end of the frame
(`WaitForEndOfFrame`), after all `Update`/`LateUpdate` work, so plugins that move bones or switch
renderers (KKPE, NodesConstraints, Renderer Editor, Timeline interpolables) are in the bake.

Props' glb material extras (0.1.7): `kk2b_shader` (game shader), and for Studio items `kk2b_color1` +
`kk2b_tint` (takes colour 1; the colour baked into the texture), `kk2b_emission`, `kk2b_light_cancel_prop`
+ `kk2b_light_cancel`, `kk2b_line` + `kk2b_line_width` + `kk2b_line_color`, and `kk2b_pattern_baked`
when the game's shader drew the item's patterns into the texture (unlit).

## scene.json

| Field | Meaning |
| --- | --- |
| `format`, `version` | `kk2blender-scene`, 1 |
| `complete` | true once every file is written |
| `screen` | Studio's window size, for the render aspect |
| `characters` | id, Studio key, name, sex, parent, card, tracks, coordinate count, coordinate at export |
| `items` | key, name, parent, track, group/category/no, colours, alpha, game asset (bundle, file) |
| `folders`, `studio_lights` | Studio's own settings for those; a Text Plugin folder also has `text` (0.1.11): string, font, font size, character size, line spacing, style, anchor, alignment, colour, `local` (the TextMesh's matrix in the folder's space), `file` (`texts/text_NNN.png`, or null when it couldn't be drawn) and `rect` (what the picture covers, in the TextMesh's space) |
| `map` | number, name, asset, option, sun (time of day), position, rotation, `parts` (each `map/part_NNN.glb` with its matrix relative to the map root) |
| `studio_cameras` | key, name, parent, track of each camera object |
| `saved_views` | Studio's saved camera views: index, matrix, fov, target distance |
| `effects` | Studio's scene effects as set at export: AO, bloom, DOF, fog, vignette, sun shafts, ramp, line width and colour, ambient shadow and its strength (0.1.8), character light, `ambient` (Unity's ambient light, 0.1.7); the per-frame values are the scene track `effects` (0.1.8) |
| `look` (0.1.8) | what the `effects` channel points at: `layout`, `luts` (file, name, size), `skyboxes` (file, material, shader, `projection`), `background_images` (file, name, fit), `ace_component` (Amplify Color's tonemapper, exposure, quality, HDR, linear colour space, mask), `camera_components` (every behaviour on the camera, its type, enabled and fields), `post_processing` (PPv2: `layer` on, `volumes` with global, weight, priority and `effects`: type and params `{value, override}`, LUT textures as `{lut, name}`) as at export |
| `audio` (0.1.8) | `layout`, `clips` (name, length, frequency, channels, file or null, source), `sources` (per `audio:<n>`: name, path, mixer group), `studio` (Studio's BGM, environment and outside-audio settings at export) |
| `warnings` (0.1.7) | scene-level notes: what the game draws that the export doesn't carry (also in diagnostics.json `scene` and diagnostics.txt) |
| `bake` | fps, frame_count, duration, source (`timeline` or `fixed_length`), settle time, track files (lists of segment files from 0.1.10), `segments` (frames per segment, count, `resumed_at_frame` and `pre_roll_frames` when continued), `cloth_vertices` |
| `kkbp` | where the KKBP request and result are, and its state |

## Add-on options (0.1.12)

Off by default; a default import is the same as before.

Blender enhancements (Import All options and the panel's "Blender enhancements"): subdivision
smoothing (Subdivision Surface, viewport 0, render 1 or 2, after the armature, cloth cache and cloth
simulation, before KKBP's outline Solidify), motion blur (render shutter, Cycles deformation blur on the
characters), volumetric fog (a box with a Principled Volume in Studio's fog colour, density
1 / (2 x start + 20 m), on while Studio's fog is on; replaces the compositor mist; nothing when the fog
is never on).

Experimental (Import All options and the panel's "Experimental physics"), each switchable per
character, garment or chain after import and back, without re-importing:

- Cloth: a Blender Cloth modifier on each Unity cloth garment: pin vertex group from `max_distance`
  (0 = fully pinned, the largest finite distance and "free" = 0, linear between), stiffness, damping,
  friction and gravity mapped from Unity's, collision on the body Part and ellipsoid colliders for the
  cloth's capsule and sphere colliders on their bones, cache over the scene range. Not baked on import
  ("Bake cloth"). "Unity cache" and "Blender" turn the point cache and the Cloth modifier on and off.
- Bone physics: a spring-bone solver in the add-on (Verlet step with damping and inertia, elasticity
  and stiffness toward the animated pose, DynamicBone's relative gravity, sphere and capsule colliders,
  fixed lengths, parents turned toward their child), run from the recorded root motion and baked onto a
  hidden proxy armature; the chain's bones copy it (Copy Transforms, local space), muted in "Recorded"
  mode, so the recorded keys are never touched.
- Particles: an emitter per exported particle system following its recorded transform, with a Blender
  particle system (count from the rate over the emitting frames, lifetime, speed, size, gravity) instancing
  a textured sprite (colour over lifetime through Particle Info). Show and hide per emitter.

These read the export folder (scene["kk2b_folder"]) when switched on the first time.

Look options (0.1.17, Import All): "Props follow the scene's light" (on) sets the toon group's
`KK2B scene light` colour to `effects.ambient` rgb x intensity (clamped to 1; Light Cancel bypasses it);
"Scene exposure" (0 stops) before the grading; "Subtitles with a Blender font" (off) ignores the
export's text pictures. The board script `kk2b_render_chunk.py` applies the first two to an imported
blend with `refresh_look 1` / `exposure <stops>` (`prop_light 0` skips the scene light) and rewrites the
subtitles with `text_font 1`.

## Point caches written on import (0.1.17)

Import All writes the per-vertex channels (`item:<key>:skin:<n>` and `cloth:<path>`) as .pc2 point
caches next to the export: `blender_cache/<mesh>_<item key>.pc2` for props, `cache/<character>_<mesh>.pc2`
for cloth. A channel is read a block of frames at a time (track segments and xor4 chunks are never
decoded whole) and each distinct pose is written once, compared bit for bit. When every frame has its
own pose the cache has one sample per frame and the Mesh Cache modifier plays it by scene frame, as
before. Otherwise the modifier plays "Custom" with `eval_frame` keyed per frame (CONSTANT across holds
and jumps, LINEAR with a key on every frame where neighbouring frames sit on neighbouring samples), so
every whole frame reads exactly its pose. Imported with motion blur on, each run of frames that move
every frame reads consecutive samples (stored again where needed), so sub-frames blend as with one
sample per frame; otherwise samples are stored in the order frames first reach them, and a frame
reached by a jump (a loop starting over) is not blended with the frame before it.
