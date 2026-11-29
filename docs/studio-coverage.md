# Studio coverage

What a Studio scene does in the game, what KK2Blender exports of it (exporter 0.1.7) and what the
Blender add-on (0.1.7) applies. Read with [bake-format.md](bake-format.md).

Status: **full** = exported and applied per frame; **static** = exported and applied as it was at export;
**approx.** = applied, but matched by eye rather than by the game's formula; **warned** = not reproduced,
written to `diagnostics.json`/`diagnostics.txt` (scene section) and `scene.json` `warnings`, and logged
by the add-on on import; **none** = neither.

Verification: all of this is tested in the sandbox only (C# format tests, pytest, Blender 5.2.5 under
qemu with KKBP, and the add-on run against the real export `kk2b_20261129_001415`'s scene tracks and
props). The exporter side that needs the running game (Unity reads, the pattern bake) compiles against
the game's reference assemblies but has not been run in Koikatsu by us; it needs a re-export to check.

## Items

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Item | transform, shown | where it is, whether it draws | `item:<key>` per frame | empty keyed, meshes hidden with it | full |
| Item | Alpha (slider / Timeline) | fades the item's alpha renderers (`_alpha`) | `item:<key>` col 14 (0.1.6), glb `kk2b_item_alpha` | multiply on alpha, whole item hidden at 0 | full (0.1.5 exports: value at export, BLEND materials) |
| Item | option-hidden child parts, renderer on/off (RendererEditor, item options) | parts don't draw | `item:<key>:vis` per renderer; glb node `kk2b_renderer`, `kk2b_active` | each mesh keyed hide_render/hide_viewport | full (0.1.7+; older exports draw every part: re-export) |
| Item | colours 1-3 (and 4: glass) | tint through the colour mask | baked into the texture at export; `item:<key>:mat` per frame (0.1.7) | colour 1 changes: multiply by now/baked (`KK2Blender item colour`) | static for colours 2-4 and pattern colours; approx. per frame for colour 1 |
| Item | patterns (masks, colours, UV, rotation, clamp) | pattern drawn by the item shader | drawn by the game's shader into UV space, unlit (`kk2b_pattern_baked`) | the baked texture | static (0.1.7; Timeline changes to patterns are not followed); a failed bake is warned |
| Item | emission colour / power | adds glow | `item:<key>:mat`; glb `kk2b_emission` | emission keyed (`KK2Blender item emission`) | full when animated; static value otherwise |
| Item | light cancel | draws unlit | `item:<key>:mat`; glb `kk2b_light_cancel` | toon shadow floor 0.72 → 1 | approx. |
| Item | line colour / width | outline | `item:<key>:mat`; glb `kk2b_line*` | Solidify inverted hull in the line colour, width × scene line width | approx. (thickness matched by eye) |
| Item | shadow colour (`color[6]`) | toon shadow tint | in `item:<key>:mat` | not applied | none (data kept) |
| Panel item | picture UV / rotation / clamp | placement of the picture | panel material drawn by the game's shader (0.1.7) | the baked texture | static |
| Item | skinned / animated (FK, Animator, dynamic bones) | shape moves | bones + skinned vertices per frame | point cache on the mesh | full |
| Screen-effect item (xukmi FX Vignette...) | shader draws a camera effect | carrier mesh (Vignette: 50 km cube) | asset/shader recognised | hidden, logged | full (hidden) |
| Rig handle (plain shape at the end of an animated folder chain) | visible handle in Studio | as an item | recognised (`rigs.py`), incl. handles below a character's bones with scale noise | hidden, kept for its motion | full |
| Material Editor on items | material property edits | look changes | the material as it is at export (texture/colour) | static | warned when the plugin is installed |

## Characters

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Character | shown (`visible`), meshes on/off (`vis:`) | hide character / parts | per frame | object and material hide keys | full |
| Character | clothes state → body alpha mask (`_alpha_a/_alpha_b`) | skin under removed clothes shows | `clothes` per frame | KKBP Force visibility 0 on frames with the top off (0.1.7) | full for dressed / off; approx. for half-off (mask kept) |
| Character | material values (`mat:`) incl. MaterialEditor runtime changes | colours, blush… | per frame | keyed where KKBP has the parameter | full where mapped; others logged |

## Lights and camera

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Camera | matrix, FOV, clip, ortho | the view | per frame | keyed | full |
| Studio light | transform, colour, intensity, enable | lighting | per frame | keyed | full |
| Studio light | shadow on/off | shadows | per frame (shadow strength) | `use_shadow` keyed (0.1.7) | full |
| Studio light | spot angle, range | cone, reach | per frame | `spot_size`, `cutoff_distance` keyed (0.1.7) | full |
| Character light (Light Chara) | lights characters | per frame | treated as the camera light (0.1.7) | full ("Studio match" preset) |
| Map lights | map lighting | per frame (owner `map`) | used when the map is imported | full |

## Map and scene

| Object | Property | Game effect | Exported | Applied | Status |
| --- | --- | --- | --- | --- | --- |
| Map | objects | the set | active parts at export only (option- and time-of-day-hidden objects aren't written) | glb parts | static |
| Map | option toggle / sun type changed during the clip | objects appear/disappear | `map:<n>:vis` per renderer of written parts (0.1.7) | meshes keyed hide_render/hide_viewport | full for objects written; objects hidden at export never appear |
| Map | sun type (day / evening / night) | sun light, fog, LUT, objects | its objects and lights as set at export | — | static; warned in the add-on |
| Scene | ambient light | ambient term | `effects.ambient` (0.1.7) | world colour in "Studio match" | approx. |
| Scene | bloom, fog, vignette, DOF, SSAO | post effects | `effects` | compositor / camera / EEVEE | approx. |
| Scene | ACE colour grading | LUT | `effects.ace` | — | warned |
| Scene | sun shafts | light shafts | `effects.sun_shafts` | — | warned |
| Scene | shadow switch | no shadows | `effects.shadow` | Studio lights don't cast shadows | full |
| Scene | ambient shadow colour | toon shadow tint | `effects.ambient_shadow` | — | warned when not default |
| Scene | global line width / colour | outline thickness | `effects.line_width`, `line_color` | scales the props' outlines; KKBP keeps its own character outlines | approx. |

## Plugins

The bake reads every transform, renderer and material at the end of each frame (`WaitForEndOfFrame`,
after all `Update`/`LateUpdate`), so plugins that move bones or switch renderers are captured: KKPE,
NodesConstraints, Timeline interpolables, Renderer Editor's on/off. The exporter writes a note for each
of these it finds installed: Material Editor (item material edits static), Renderer Editor (shadow
casting not exported), Studio Scene Settings (skybox etc. not exported), PostProcessingEffect and
TwoLut (post effects / LUTs not exported).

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
