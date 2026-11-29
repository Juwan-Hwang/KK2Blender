# Export folder format (version 1)

What **Export All** writes and **Import All** reads.

```
kk2b_<yyyyMMdd_HHmmss>/
  scene.json        what is in the scene; written last, with "complete": true
  cards/c00.png     each character's card, saved from Studio
  tracks/c00.k2t    per-frame data of character c00
  tracks/scene.k2t  per-frame data of everything else
  tracks/time.k2t   the Timeline time of each frame
  meshes/           KKBP bundles of the characters
  props/item_N.glb  each Studio item's meshes and materials, in the item's space
  map/part_NNN.glb  the map's meshes with baked lightmaps (UV1, Unity RGBM); hidden objects too (0.1.8)
  luts/lut_NNN.png  colour LUTs the camera uses (Amplify Color, TwoLut, PPv2), 32 x 1024 strips (0.1.8)
  background/       sky_NNN.png (the skybox, equirectangular) and the background pictures (0.1.8)
  audio/clip_NNN.*  every sound that plays during the clip, as WAV (or the outside-audio file as is) (0.1.8)
```

## Space

Everything is in Unity's space: left-handed, +Y up, game units. A matrix is the top three rows of
a 4x4 transform, row-major (12 floats). The add-on converts with one rule (`space.py`): a Unity
vector (x, y, z) is Blender (-x, -z, y), and a matrix M becomes C M Cᵀ.

## Track files (.k2t)

```
"K2T1"                     4 bytes
header length              u32 little-endian, a multiple of 4
header                     UTF-8 JSON
data                       float32 little-endian, one block per channel
```

The header holds `frame_count`, `channels`, and the subject's own fields. A channel is

| Field | Meaning |
| --- | --- |
| `name` | what it records, see below |
| `kind` | the record layout (`matrix`, `bool`, `weights`, …) |
| `width` | floats per record |
| `start` | first frame with a record |
| `count` | records from `start` |
| `constant` | every record is the same; only one is stored |
| `offset` | byte offset of its block in the data |

Frames outside `start .. start + count - 1` have no record, and frames inside where the object didn't
exist (an outfit rebuilt) hold NaN.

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
| `cloth:<path>` | 3 × vertices | Unity Cloth vertex positions, local to the cloth renderer |
| `shadow:<path>` (0.1.8) | 1 | the renderer's shadow mode: cast mode (0 off, 1 on, 2 two-sided, 3 shadows only) + 4 when it receives shadows (Renderer Editor switches these) |

`<path>` is the transform's path below the character root, names joined by `/`; a second sibling
with the same path gets `#2`. Header fields: `renderers` (per path: renderer name, owner such as
`clothes:0` or `accessory:3`, mesh name, blend shape names, material names), `face` (pattern counts),
`eye_textures` (which renderer, material and texture names), `eyesets` (id, name, eye pattern, gag).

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
| `light:<n>` | 20 | world matrix, RGB, intensity, range, spot angle, enabled, shadow strength |
| `map` | 13 | map root world matrix, shown |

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
| `folders`, `studio_lights` | Studio's own settings for those |
| `map` | number, name, asset, option, sun (time of day), position, rotation, `parts` (each `map/part_NNN.glb` with its matrix relative to the map root) |
| `studio_cameras` | key, name, parent, track of each camera object |
| `saved_views` | Studio's saved camera views: index, matrix, fov, target distance |
| `effects` | Studio's scene effects as set at export: AO, bloom, DOF, fog, vignette, sun shafts, ramp, line width and colour, ambient shadow and its strength (0.1.8), character light, `ambient` (Unity's ambient light, 0.1.7); the per-frame values are the scene track `effects` (0.1.8) |
| `look` (0.1.8) | what the `effects` channel points at: `layout`, `luts` (file, name, size), `skyboxes` (file, material, shader, `projection`), `background_images` (file, name, fit), `ace_component` (Amplify Color's tonemapper, exposure, quality, HDR, linear colour space, mask), `camera_components` (every behaviour on the camera, its type, enabled and fields), `post_processing` (PPv2: `layer` on, `volumes` with global, weight, priority and `effects`: type and params `{value, override}`, LUT textures as `{lut, name}`) as at export |
| `audio` (0.1.8) | `layout`, `clips` (name, length, frequency, channels, file or null, source), `sources` (per `audio:<n>`: name, path, mixer group), `studio` (Studio's BGM, environment and outside-audio settings at export) |
| `warnings` (0.1.7) | scene-level notes: what the game draws that the export doesn't carry (also in diagnostics.json `scene` and diagnostics.txt) |
| `bake` | fps, frame_count, duration, source (`timeline` or `fixed_length`), settle time, track files |
| `kkbp` | where the KKBP request and result are, and its state |
