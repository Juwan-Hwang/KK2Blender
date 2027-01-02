# Studio coverage

What a Studio scene does in the game, what KK2Blender exports of it (exporter 0.1.8) and what the
Blender add-on (0.1.8) applies. Read with [bake-format.md](bake-format.md).

Status: **full** = exported and applied per frame; **static** = exported and applied as it was at export;
**approx.** = applied, but matched by eye rather than by the game's formula; **warned** = not reproduced,
written to `diagnostics.json`/`diagnostics.txt` (scene section) and `scene.json` `warnings`, and logged
by the add-on on import; **none** = neither.

Verification: all of this is tested in the sandbox only (C# format tests, pytest, Blender 5.2.5 under
qemu with KKBP, and the add-on run against the real export `kk2b_20261129_001415`'s scene tracks and
props, plus synthetic 0.1.8 tracks for the look, audio, shadow and item-material channels). The exporter
side that needs the running game (Unity reads, the pattern bake, LUT/skybox/audio capture) compiles
against the game's reference assemblies but has not been run in Koikatsu by us; it needs a re-export to
check.

## Items

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Item | transform, shown | where it is, whether it draws | `item:<key>` per frame | empty keyed, meshes hidden with it | full |
| Item | Alpha (slider / Timeline) | fades the item's alpha renderers (`_alpha`) | `item:<key>` col 14 (0.1.6), glb `kk2b_item_alpha` | multiply on alpha, whole item hidden at 0 | full (0.1.5 exports: value at export, BLEND materials) |
| Item | option-hidden child parts, renderer on/off (RendererEditor, item options) | parts don't draw | `item:<key>:vis` per renderer; glb node `kk2b_renderer`, `kk2b_active` | each mesh keyed hide_render/hide_viewport | full (0.1.7+; older exports draw every part: re-export) |
| Item | colours 1-3 (and 4: glass) | tint through the colour mask | baked into the texture at export; `item:<key>:mat` per frame (0.1.7) | colour 1 changes: multiply by now/baked (`KK2Blender item colour`) | static for colours 2-4 and pattern colours; approx. per frame for colour 1 |
| Item | additive shaders (`main_item_studio_add`: 色影 glow cards; map `Particles/Additive`) | Blend One One, unlit, no depth write | glb `kk2b_shader`, colours from `item:<key>:mat` | the game program's sum (gamma space) as Emission added to a Transparent BSDF, BLENDED, back faces culled; colours/Alpha keyed (0.1.22) | full for main_item_studio_add; others tex.rgb x tex.a x colour 1 (inferred) |
| Item | patterns (masks, colours, UV, rotation, clamp) | pattern drawn by the item shader | drawn by the game's shader into UV space, unlit (`kk2b_pattern_baked`) | the baked texture | static (0.1.7; Timeline changes to patterns are not followed); a failed bake is warned |
| Item | emission colour / power | adds glow | `item:<key>:mat`; glb `kk2b_emission` | emission keyed (`KK2Blender item emission`) | full when animated; static value otherwise |
| Item | light cancel | draws unlit | `item:<key>:mat`; glb `kk2b_light_cancel` | toon shadow floor 0.72 → 1 | approx. |
| Item | line colour / width | outline | `item:<key>:mat`; glb `kk2b_line*` | Solidify inverted hull in the line colour, width × scene line width | approx. (thickness matched by eye) |
| Item | shadow colour (`color[6]`) | toon shadow tint | in `item:<key>:mat` and the material's `_ShadowColor` | toon shadow tint, overlaid with the scene's ambient shadow, keyed per frame (0.1.8) | approx. |
| Item | shadow casting / receiving (Renderer Editor, item options) | shadows | `item:<key>:shadow` per renderer (0.1.8) | each mesh's shadow visibility keyed; "shadows only" hides it from the camera but keeps it casting | full for casting; receive off warned (no Blender equivalent) |
| Panel item | picture UV / rotation / clamp | placement of the picture | panel material drawn by the game's shader (0.1.7) | the baked texture | static |
| Item | skinned / animated (FK, Animator, dynamic bones) | shape moves | bones + skinned vertices per frame | point cache on the mesh | full |
| Item | dynamic bones, Blender simulation (experimental, off by default) | the game simulates the prop's chains | scene header `item:<key>:dynbone:<path>` (Studio 0.1.14: 0.1.10-0.1.13 wrote none), bones and skinned vertices per frame | the spring-bone solver on the prop's chains; which one or two bones carry each vertex is learnt from the recording (no skin weights are exported); a second point cache moves the recorded vertices by how the simulated bones differ; switchable per chain, recorded by default (0.1.29) | approximate (Blender's solver; linear blend of at most two bones per vertex) |
| Item / map | ParticleSystem (experimental, off by default) | Unity particles | scene header `particles` (main module, emission, shape, colours, size, renderer incl. `enabled` and `render_mode`, texture) + `particles:<owner>:<path>` emitter per frame: matrix, emitting, live count, shown (Studio 0.1.10) | one Blender particle system per system that the game draws and that emits in the recording (0.1.29 skips renderer-off and never-emitting systems), instancing a textured sprite that faces the scene camera (0.1.29; horizontal billboards stay flat); no shadows; cache over the whole clip | approximate (no noise, sub-emitters, trails, most over-lifetime curves) |
| Screen-effect item (xukmi FX Vignette...) | shader draws a camera effect | carrier mesh (Vignette: 50 km cube) | asset/shader recognised | hidden, logged | full (hidden) |
| Rig handle (plain shape at the end of an animated folder chain) | visible handle in Studio | as an item | recognised (`rigs.py`), incl. handles below a character's bones with scale noise | hidden, kept for its motion | full |
| Material Editor on items | material property edits | look changes | every changing material value per renderer and slot, `mat:item:<key>:<renderer>:<slot>` (0.1.8) | colour, shadow colour, emission, light cancel, outline, main texture offset/scale keyed per frame | full for those properties; texture swaps during the clip and properties the props' materials have no input for stay as at export (warned) |

## Characters

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Character | shown (`visible`), meshes on/off (`vis:`) | hide character / parts | per frame | object and material hide keys | full |
| Character | clothes state → alpha masks (`_alpha_a/_alpha_b` on the body, o_bra_a/b, o_inner_a/b) and the mask's UV set (`_AlphaMaskuv`) | skin under removed clothes shows; a body-tights bra isn't cut where the top no longer covers it | `clothes` per frame, material floats | KKBP Force visibility keyed per frame: 2 dressed, 1 half off, 0 off (0.1.7 body off only; 0.1.28 half off + bra/inner); `_AlphaMaskuv` masks read with the second UV set (0.1.28) | full (KKBP's parser: R at 2, R or G at 1; equals the game on KK masks, white in G wherever white in R) |
| Character | material values (`mat:`) incl. MaterialEditor runtime changes | colours, blush… | per frame | keyed where KKBP has the parameter | full where mapped; others logged |
| Character | shadow casting (Renderer Editor) | shadows | `shadow:<path>` per renderer (0.1.8) | object casts while any of its renderers does; "shadows only" hidden from the camera, still casting | full for casting; receive off warned |
| Character | Studio's toon globals (ambient shadow, line width, line colour) | toon shadow tint, outline | `effects` channel per frame (0.1.8); scene.json `effects` for older exports | KKBP template parameters keyed where they change; KKBP outline thickness scaled by the line width | full where KKBP's templates model them |

## Lights and camera

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Camera | matrix, FOV, clip, ortho | the view | per frame | keyed | full |
| Studio light | transform, colour, intensity, enable | lighting | per frame | keyed | full |
| Studio light | shadow on/off | shadows | per frame (shadow strength) | `use_shadow` keyed (0.1.7) | full |
| Studio light | spot angle, range | cone, reach, falloff | per frame | `spot_size`, `cutoff_distance` keyed (0.1.7); a point light's radius = range / 5 with soft falloff, which draws Unity's falloff 1 / (1 + 25 d² / range²) (0.1.21) | full |
| Character light (Light Chara) | lights characters | per frame | treated as the camera light (0.1.7) | full ("Studio match" preset) |
| Map lights | map lighting | per frame (owner `map`) | used when the map is imported | full |

## Map and scene

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Map | objects | the set | every part, hidden ones too (glb node `kk2b_active` false) (0.1.8) | glb parts, hidden at export → hidden until shown | full |
| Map | option toggle / sun type changed during the clip | objects appear/disappear | `map:<n>:vis` per renderer (0.1.7; hidden objects included from 0.1.8) | meshes keyed hide_render/hide_viewport | full |
| Map | sun type (day / evening / night) | sun light, fog, LUT, ambient, objects | objects and lights per frame; LUT, fog and ambient in `effects` (`map_sun`, `map_option`) (0.1.8) | follows through the objects, lights, colour grading, world colour | approx. (world colour from Unity's ambient) |
| Scene | ambient light | ambient term | `effects` `ambient_r/g/b` per frame (0.1.8; scene.json `effects.ambient` 0.1.7) | world colour in "Studio match", keyed | approx. |
| Scene | bloom, fog, vignette, DOF, SSAO | post effects | `effects` channel per frame (0.1.8) | compositor / camera / EEVEE | approx. |
| Scene | Amplify Color grading (Studio's ACE LUT) and TwoLut's second LUT | LUT | `effects` `ace_lut`, `ace_lut_blend`, `ace_blend`; LUT strips in `luts/` (0.1.8) | compositor LUT group mixing lerp(LUT, blend LUT, blend) per frame | full in gamma space; tonemapping, masks and linear colour space warned |
| Scene | sun shafts | light shafts | `effects` `sun_*` per frame (0.1.8) | Blender's Sun Beams glare: position, colour, threshold, strength keyed | approx. (always warned as an approximation) |
| Scene | shadow switch | no shadows | `effects` `shadow_on` | Studio lights don't cast shadows | full |
| Scene | ambient shadow colour / strength | toon shadow tint | `effects` `ambient_shadow_r/g/b/a` per frame (0.1.8) | KKBP materials' ambient + strength; props' shadow tint | full on KKBP materials; approx. on props |
| Scene | global line width / colour | outline thickness, colour | `effects` `line_width`, `line_color_a` per frame (0.1.8) | KKBP line width / colour parameters and outline thickness; props' outlines | full on characters where KKBP models it; approx. on props |
| Scene | skybox / camera background colour / background picture (Studio's or the map's) | what's behind the scene | `effects` `clear_flags`, `bg_r/g/b`, `skybox`, `bg_image`; skybox as an equirectangular picture and pictures in `background/` (0.1.8) | world seen by camera rays only, switched per frame; picture stretched over the frame | full (skybox as a panorama) |
| Scene | PostProcessingEffect (PPv2 volumes) | post effects | scene.json `look.post_processing`: volumes as at export (0.1.8) | bloom (the stack's soft-knee threshold, levels and intensity; Gaussian levels stand in for its pyramid, 0.1.21), vignette, depth of field, colour grading (exposure, contrast, saturation, filter, LUT), ambient occlusion, motion blur, chromatic aberration | static; mirrored subset approx.; the rest warned |
| Scene | sound (BGM, environment, outside audio, voices, anything an AudioSource plays) | audio | `audio:<n>` per source per frame; clips in `audio/` (0.1.8) | sound strips in the sequencer from each start/stop/restart, at real speed, looped, volume keyed | full for timing and volume; mixer group volumes warned |

## Plugins

The bake reads every transform, renderer and material at the end of each frame (`WaitForEndOfFrame`,
after all `Update`/`LateUpdate`), so plugins that move bones or switch renderers are captured: KKPE,
NodesConstraints, Timeline interpolables, Renderer Editor's on/off. The exporter writes a note for each
of these it finds installed (0.1.8): Material Editor (character and item material values per frame;
texture swaps during the clip and properties without a Blender input stay as at export), Renderer Editor
(on/off and shadow casting per frame; shadow receiving off isn't reproduced), Studio Scene Settings (clip
planes captured; Map Masking not reproduced), PostProcessingEffect (volumes as at export, mirrored subset)
and TwoLut (second LUT exported and mixed as in the game).

## Remaining gaps (warned)

- Amplify Color's tonemapping (HDR camera) and masks (texture or depth); LUT grading assumes gamma space
  when the game renders linear.
- Sun shafts: Blender's Sun Beams glare is an approximation of Unity's SunShafts.
- PostProcessingEffect: effects outside the mirrored subset, colour grading temperature / tint / hue
  shift, its tonemappers; volume changes during the clip (exported as at export).
- Shadow receiving switched off (Renderer Editor): no Blender equivalent.
- Material Editor: texture swaps during the clip; properties the props' simple materials have no input
  for.
- Item patterns: Timeline changes to patterns aren't followed (baked as at export); a failed bake.
- Item colours 2-4 and pattern colours per frame (baked as at export).
- The game's audio mixer group volumes (each sound plays at its own source's volume).
- Studio Scene Settings' Map Masking.
- Exports from before 0.1.8: the add-on names what a re-export would add.

## The real export kk2b_20261129_001415 (exporter 0.1.5)

- 31 `sphere` items (`studio/item_shape.unity3d`, 10 cm, white, Alpha 1, shown on every frame) hang at
  the ends of folder chains under the three characters (hands, feet, hips, head...): pose-rig handles.
  The game draws them too as far as the bake shows (shown, Alpha 1); nothing in the export says they
  were hidden. Add-on 0.1.6 hid 29 of them as rig handles; spheres 207 and 288, below 祀's hand bones,
  were left visible because they inherit a 1.003 scale from the bone. 0.1.7 hides all 31 (verified by
  importing the export's scene tracks and props in Blender).
- `平面（通常）` (1007), a 0.39 m plane 0.38 m in front of the camera, parented to the `camera` folder,
  Alpha 0: hidden from 0.1.6 on (all frames).
- `Vignette` (1000, xukmi FX): a 50 km cube carrying a camera effect: hidden by 0.1.7.
- 11 `球(通常）` spheres (mod item, under the `map` folder, 4-8 m from the characters): scenery, drawn.
- Kondo Takuma: every clothes state is 3 (off) on every frame, so the game draws his whole body; KKBP
  applied the outfit's alpha mask, making the skin under the missing clothes see-through. 0.1.7 sets
  Force visibility 0 on his body material (all frames). Re-import needed, no re-export.
- No map; one Studio point light; effects: ACE LUT 3 at 0.35 (warned), bloom, vignette, SSAO.
- Per-renderer visibility, item colour/emission tracks, pattern bakes and outlines need a re-export with
  0.1.7: none of this export's items use patterns, emission or option-hidden parts as far as their
  glb and scene.json show (all `item_shape` spheres and plain planes).
