# Endfield look (0.1.9)

One click (**KK2Blender > Endfield look > Apply**) puts an Arknights: Endfield style toon layer over the
KKBP materials of every character in the scene. It is a Blender port of the character shading of
**Talos Shader Tech Preview v0.1.8** (nekochan1122, `github.com/nekochan1122/TalosShader-TechPreview`),
the KKS CharaStudio renderer, rebuilt as Blender node groups from what its compiled programs and its
plugin do. It works for any KKBP character: no per-character tables, no card matching.

What it is not: no Talos code, shader or texture is part of KK2Blender. The layer is our own code; the
numbers it takes from Talos (light rigs, page lights, the floats the plugin writes on every material,
the most common material values per material class) are in `blender_addon/kk2blender/endfield_data.json`,
which holds numbers and texture *names* only. Textures (ramps, the face SDF, LUTs, the grade LUT) are read
at apply time from the user's own Talos install (the **Talos folder** setting) and are never copied into
the .blend's add-on data, the repository or the release zip.

## How it hooks into KKBP

Every KKBP light/dark material keeps its own nodes. The layer adds, per material:

`Coords` (SDF / matcap UVs, the key in the head's plane) -> `Light` (N.L, face SDF, ramp UV, skin edge
tint, shadow LUT UVs) -> `Shade` (ramp, shadow colour, ambient + fill, key GGX, hair bands, matcap, page
lights) -> `Grade` (Talos's grade LUT) and feeds the result into **both** the Light and the Dark input of
KKBP's `shader` group, so KKBP's alpha masks, Hidden keys, outlines and visibility drivers keep working.
`Remove` relinks KKBP's own sources; `Apply` again first removes the previous application (keeping the
per-material overrides), so nothing stacks.

The shared node groups read the scene-wide values from one `KK2Blender Endfield Settings` group
(rig values, key direction, page lights), which the UI writes and drivers keep in step with the camera,
the head bone and the page-light empties.

## Feature table

Legend: **1:1** = same formula and constants as the Talos program/plugin (read from the decompiled DX11
programs and the decompiled plugin); **approx.** = same intent, different means; **not ported** = with
the reason.

| Talos feature | Talos logic | Ours | Status | Verified by |
|---|---|---|---|---|
| Key light following the camera | `NprLights.KeyDir`: camera yaw + BiasY, elevation max(BiasX, camera pitch) | drivers on the camera's matrix (`_key_expressions`) | 1:1 | Blender test vs `em.key_direction` for 3 cameras; pytest (elevation floor, yaw) |
| Light rig presets | `RigPresets` / `RigValues` (11 characters + default) | `endfield_data.json` `rigs`, UI enum, editable values | 1:1 values | pytest |
| Per-material floats | `ApplyLightRig`: `LightRigFloats` + rig values (KeyRadiance, DirectMul, EnvMul -> _ShadowIntensity, ...), `_RimColor` black | `push_settings`, `em.material_values` | 1:1 | pytest |
| Range bias | N.L + `_ShadowOffset` x `_DisableBackLitFlatten`, clamped | Light group | 1:1 | Blender graph test |
| Diffuse ramp | `_DiffRampMap` read at (N.L/2+1/2, half-texel clamped); A = lit amount, RGB = terminator tint with chroma-weighted luminance keep (clamp 0..1.5) | Shade group; the ramp texture from the Talos folder (contract below), else coarse control points | 1:1 (with the texture), approx. (fallback points) | Blender graph test (no-ramp branch); pytest |
| No-ramp terminator | smoothstep((N.L - 0.25)/0.75) | Shade group | 1:1 | Blender graph test, pytest |
| Shadow colour | brightness then saturation around luminance, or the 32-slice `_ShadowLutTex` (sRGB-encoded albedo in) | Light (LUT UVs) + Shade | 1:1 | Blender graph test (brightness/saturation branch) |
| Ambient / fill | hue-normalised `_AmbientColor` / `_SkinAmbientColor`, flat ambient lerp by lit, fill = sat(dot(radial, fillDir)+offset) x scale + bias, x `_AmbientIntensity` (clamp 1.5), x `_DirectMul` | Shade group | 1:1 | Blender graph test, pytest |
| Skin key colour | `_SkinMainLightColor` when `_UseSkinTint` | Shade group | 1:1 | read |
| Key specular | GGX D x V with the shaders' view-biased half vector (2 camBack' + L + 3V), clamp(D V - 6.1e-5, 0, 20), F0 = lerp(0.04 x _Specular, albedo, metallic), lit-dependent strength | Shade group | 1:1 | checked by eye (view dependent) |
| Specular ramp | `_SpecRampMap` (with `_SpecRampIridescentMode` 0): F0 x ramp(u = sat(a^2 D), v = sat(roughness (1 - metallic))) | `Spec Ramp UV` group + texture | 1:1 (key specular) | pytest (`spec_ramp_uv`), render |
| Saturation boost | 1 + clamp(lum - 0.5, 0, 0.5)^2 around luminance | Shade group | 1:1 | Blender graph test, pytest |
| Face SDF | `_SDFLightmap` (R+G)/2, mirrored by L.right, threshold from L.forward in the head plane, smoothstep window, 2|-h ceil(h) - s| - 1; `_SDFMask` G keeps plain N.L | Coords + Light groups, head axes from an empty on the head bone | 1:1 | Blender graph test vs `em.face_sdf`; render (shadow side) |
| Skin edge tint (rim off) | toward `_SDFRimColor` at grazing angles; face: view-front weighted by mask R/B | Light group | 1:1 | pytest |
| Hair highlight bands | two Kajiya-Kay bands (`_AnisotropyValue` sin^200, `_AnisotropyValue2` sin^floor(200 (1 - `_AnisotropyRange2`)) x `_AnisotropyColor2`), edge fade, band 1 coloured by `_SpecRampMap` at (band 1, (T.H > 0) min(edge^2, 1)) and covering band 2 by its peak | Shade + `Hair Ramp UV` groups | band maths and ramp 1:1; tangent approx.: the game bends the tangent with `_AnisotropyDirX` and its stroke map in the game's hair UVs, KK hair has other UVs, so the tangent is the head's up axis projected on the surface | render |
| Eye matcap | view-space normal matcap RGB + A, lit like the specular | Coords + Shade | 1:1 | render |
| Character page lights | `OverviewLights.PageData` per character: types 0 toon point, 1 toon, 2 spec only, 3 rim, 4 fog; Unity attenuation, spot cone, follow node (root / hips / head) | 13 light slots in the Settings group driven by empties | 1:1 | pytest (uniforms); render |
| Grade | `_GradeLutTex`: LogC(colour x `_GradeExposure`) -> 1024x32 strip, two slices blended | Grade group (LUT from the Talos folder), else the LUT's measured grey curve | 1:1 (with the LUT), approx. (curve) | Blender graph test (curve), pytest (coordinates) |
| Outlines | inverted hull, `_OutlineWidth` x width scale, colour brightness/saturation from albedo | KKBP's outlines scaled; colour step in the Light group; back faces hidden through KKBP's Hidden input so the hull also draws in Cycles | approx. (KKBP's hull, not Talos's smoothed-normal bake) | render |
| Translucent hair over the eyes (hairt) | stencil pass drawing eyes/brows through the bangs | geometry-nodes copies of the eye/brow faces moved toward the camera, faded to 0.75; the face is copied too as an invisible occluder (clear glass with IOR 1 to camera rays, transparent to the rest; an eye copy reached through it, i.e. at transmission depth > 0, is dropped, so the eyelids still cover the eye mesh; transmission rather than transparent depth so the lash and eyeline alpha cards don't hide the eye behind them), and the copies keep their material slot by value (after KKBP's Solidify outline they otherwise fell on an empty slot and rendered white) | approx. | render (head close-ups), Blender test (material slots) |
| Display stage, floor shadow, floor reflection | stage mesh + planar reflection / shadow | a disc with a shadow catcher, optional glossy reflection, a sun along the key | approx. | render |
| Skin tone match | `SkinStats` / `CardSkinTone` + `_AlbedoCorr*` | `set_skin_tone`, `em.skin_stats`, `em.albedo_fix` | 1:1 | pytest |
| Self-shadow | `_EFShadowMap` (off by default: `Character shadow/Self-shadow` false) | not added (Talos default off) | not ported (default off) | - |
| Contact shadow | screen-space (off by default) | - | not ported (default off; Cycles shadows itself) | - |
| Vignette | `_EFVignette` (zeroed by the preview plugin: `DisableRenderGlobals`) | - | not needed (disabled in Talos) | - |
| Material rim light | `_RimColor` x `_RimIntensity` (the plugin writes `_RimColor` = black) | - | not needed (off in Talos) | - |
| Environment / cube-map reflections | BC6H cube map in the shader bundle, split-sum polynomial | - | not ported: the cube map is a game asset inside Talos's bundle (BC6H); decoding and shipping it is redistribution, and reading it from the user's install needs a Unity bundle reader in Blender | - |
| Normal / bump, metallic-gloss, emission, emotion, highlight, hair stroke / line maps | game-mesh textures (`_BumpMap`, `_MetallicGlossMap`, `_EmotionMap`, `_HighlightMap`, `_StrokeMap`, `_LineMap`) | KKBP's own maps stay on KKBP's side | not portable: they are drawn in the game meshes' UVs; KK cards have different UVs | - |
| Clear coat, parallax, silk stockings, character VFX, stylized fresnel | material features off in every common class profile (mode 0) | - | not ported (off in Talos's game materials) | data |

## Texture contract (the user's Talos folder)

The layer looks the files up by name anywhere under the folder (game folder, `BepInEx/plugins/EndFieldStudio`
or an unpacked texture pack), preferring `renderkit/common`. Per kind, the names come from the material
class profile in `endfield_data.json` (the most common texture of that class among Talos's game materials):

| Role | Contract | Colour space | Used by |
|---|---|---|---|
| `_DiffRampMap` (`*_RD`) | N x 1, RGB terminator tint, A lit amount | raw | every kind |
| `_SpecRampMap` (`*_RS`) | 256 x 256 (or N x 1), u highlight / peak, v roughness x (1 - metallic) | raw | cloth, gloss, metal, hair |
| `_ShadowLutTex` (`*_lut_D`) | 1024 x 32, 32 slices along u (blue), sRGB albedo in | sRGB | skin, face, mouth, lines |
| `_SDFLightmap` (`*_SDF`) | R, G distances in the face UVs, drawn for a light on the head's right | raw | face |
| `_SDFMask` (`*_cm_M`) | R edge tint, G keeps plain N.L, B edge scale | raw | face |
| `_MatcapTex` | RGB + A on the view-space normal | sRGB | eyes |
| `endfield_grade_lut` | 1024 x 32 grade LUT, LogC in | sRGB | every material |

Every slot can be overridden per kind or per material in the panel. Without a Talos folder the layer
uses coarse ramp control points (`fallback_ramps`, 17 points sampled from the common ramps) and
the grade LUT's measured grey curve; it has no face SDF then (the face uses plain N.L).

## Values taken 1:1 from Talos's files

- `rigs`, `rig_class_defaults`, `default_rig`: `RigPresets.cs` / `RigValues.cs` of `EndFieldStudio.dll`.
- `pages`: `OverviewLights.PageData` (every character page light: type, colour, range, cone, falloff,
  data, position, rotation, follow node).
- `light_rig_floats`: `EndFieldStudio.LightRigFloats`; `config`: the plugin's config defaults.
- `shader_defaults`: the property defaults of the five CharacterNPR shaders (from the zipmod's shader
  property table).
- `class_profiles`: per material class (body, face, hair, cloth, iris, brow, plus cloth metal / gloss),
  the most common value of every property among the game materials in `EndField.materials.gz`, and the
  most common texture names.
- Shader constants in `endfield.py` / `endfield_math.py` (luminance weights, LogC, LUT strip layout, GGX
  clamps, rim and smoothstep windows, the half vector) are the programs' float literals; the pytest
  `test_constants_are_in_the_talos_programs` checks them against the decompiled text when it is present.

`tools/talos/extract_talos_data.py` rebuilds the numbers file from a local Talos install (nothing of it
is shipped).

## How it was verified

- `tests/python/test_endfield_0_1_9.py`: the formulas, the rig mapping, the numbers file (numbers and
  names only), the classifier, and the shader constants against the decompiled programs.
- `tests/blender/run_tests.py` (`test_endfield_*`): the node groups rendered in Cycles on sample inputs
  against `endfield_math` (shade, face SDF, grade curve), the key driver against the camera, apply twice
  (nothing stacks) and remove (KKBP's links and values back as they were).
- A real KKBP character (Cycles, same camera and frame): before (plain KKBP) and after renders.

EEVEE is untested: the sandbox's emulated Blender hangs in EEVEE. The node groups use only nodes both
engines support (no Shader to RGB), and the outline fix draws the same in both, but nothing has been
rendered in EEVEE yet. The eyes-through-bangs occluder relies on Cycles' Light Path > Transmission Depth and a glass BSDF;
EEVEE may not report it the same way (untested), so there the eye-white copies may show over the eyelids: turn **Eyes and brows
through bangs** off if they do.

Known limits of the eyes-through-bangs copies: they draw over every hair strand in front of the eyes, not
only the bangs, so from a three-quarter view the far eye's lashes show as a dark patch on the hair that
crosses it; and the copies are moved toward the camera along their view rays, so a very close camera
(nearer than the through distance) can clip them.
