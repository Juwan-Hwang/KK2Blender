# Shader mapping and card compatibility

KKBP's KK Template Set draws a material from three things the exporter decides: its **Material Role**
(face, body, hair...), its **Blend Mode** (opaque, cutout, alpha, glasses) and its **light/dark bake**
(the main texture rendered lit from the front and from behind). KKBP models KK's own shaders and
xukmi's; every other shader (Material Editor swaps such as KKUTS, mod items with Unity Standard) still
renders plausibly when those three are right. This page lists how each shader family is treated
(`kk_plugin/src/Format/Bundle/ShaderFamilies.cs`, unit tested in `kk_plugin/tests/CompatTests.cs`).

## Material values: every property of the shader

Unity 5.6 can't list a shader's properties, so the exporter reads them from tables:

- its own, `kk_plugin/data/shader-properties.json`, built by `tools/build_shader_table.py` from the card
  audit's dump of the mod shaders (KKUTS family, KKUSS, IBL, Goo, BetterMatcap, Fur, Rinfu stocking...),
  Unity's Standard/legacy/particle shaders, UTS2 and Toony Colors Pro 2, plus every Material Editor
  property name seen on the audited cards (tried on every shader);
- KKBP's `shader-properties.json`, read from the KKBP exporter's assembly when it is loaded in the game;
- KK's character shader properties (the 0.1.4 fixed list), always tried.

A shader the tables list is read with its own properties; any other shader with the union of all of
them. The material is asked for each (`HasProperty`), so extra names cost nothing. Colours, floats,
vectors and textures go into `materials.json` in KKBP's format (`colors`, `floats`, `vectors`,
`textures`); a non-finite value is left out (KKBP's reader rejects it). Per-frame material keying
(`MaterialSampler`, the bake's `mat:` channels) keeps its fixed list of values the game animates.

## Families

| Family | Shaders | Modelled by KKBP | Bake | Blend Mode | Main texture / colour / shade | Normal map | Role |
| --- | --- | --- | --- | --- | --- | --- | --- |
| kk | KK's Shader Forge and Koikano shaders, and the low-detail `main_hair_low`, `main_item_low`, `main_opaque_low2`, `main_opaque_culloff` | yes | game | name/queue (0.1.4 rules) | KK's | `_NormalMap` | hair shaders: `hair` |
| xukmi | `xukmi/*` | yes | game | name/queue | KK's | `_NormalMap` | `*Hair*`: `hair` |
| kkuts | `KKUTS*` (KKUTS, alpha, item, hair, eye, eyew, `_Tess`) | no | game; `_Outline_Width`, `_Farthest_Distance` zeroed; matcap, angel ring and normal maps cleared | name/queue (`KKUTSalpha*` alpha) | `_MainTex`/`_BaseMap`, `_BaseColor`/`_Color`, `_1st_ShadeColor` | `_NormalMap` | `KKUTShair*`: `hair` |
| uts2 | `UnityChanToonShader/*` | no | as kkuts | `*TransClipping`/`*Clipping`: cutout | as kkuts | `_NormalMap` | hair names: `hair` |
| kkuss | `KKUSS*` | no | game; `_outline` zeroed, normal maps cleared | name/queue | `_MainTex`, `_Color` | `_NormalMap` | `KKUSShair`: `hair` |
| ibl | `IBL_Shader*` | no | game; metal, gloss and `_Outline` zeroed, metal/normal maps cleared | `*alpha*`: alpha, `*cutoff*`: cutout | `_MainTex`, `_Color` | `_NormalMap` | — |
| standard | `Standard`, `Standard (Specular setup)`, `Az/Standard*`, `Legacy Shaders/*`, `AIT/*` | no | game; metal and gloss zeroed, metal/normal maps cleared | `_Mode`: 0 opaque, 1 cutout, 2-3 alpha; else queue | `_MainTex`, `_Color` | `_BumpMap` | — |
| tcp2 | `Toony Colors Pro 2/*`, `arktoon/*` | no | game; metal, gloss and outline zeroed | name/queue | `_MainTex`, `_Color`, `_SColor` | `_BumpMap` | — |
| stocking | `Rinfu/StockingShader` | no | game; `_OutlineWidth` zeroed | queue (alpha) | `_Maintex`, `_StockingColorTint`/`_Color` | `_Normalmap` | — |
| matcap | `BetterMatcap`, `MatCap*` | no | flat (the matcap's average colour without a main texture) | name/queue | `_MainTex`, `_Color` | — | — |
| goo | `Goo` | no | flat | alpha | `_Albedo`/`_MainTex`, `_Color` | — | — |
| fur | `Fur/*`, `Az/Fur` | no | flat | queue (alpha) | `_MainTex`/`_FurTex`, `_Color` | — | — |
| scroll | `DA/Chara/TextureScroll`, `DualScroll` | no | flat | name/queue | `_MainTex`, `_Color` | — | — |
| kk_texture | `Shader Forge/main_texture_studio` | no | flat | name/queue | `_MainTex`, `_Color` | — | — |
| effect | `Particles/*`, `Xffect/*` (but heat distortion), `DA/*`, `HOTATE/*`, `Unlit/Glitch*`, `FXHologram`, `Space`, `Custom/AlphaDependingDistance`, `KriptoFX/*` | no | flat | alpha | `_MainTex`, `_TintColor`/`_Color` | — | — |
| screen_effect | `Xffect/heat_distortion_t2`, `*distortion*`, `*Blur*`, `LTZ/RGB_Disturbance` | no | invisible (fully transparent) | alpha | — | — | — |
| unlit | other `Unlit/*` | no | flat | name/queue | `_MainTex`, `_Color` | — | — |
| unknown | anything else | no | game, with the empty-bake check | name/queue | `_MainTex`, `_Color` | `_NormalMap`/`_BumpMap` | hair names: `hair` |

- **Game bake**: the game's own shader draws the material on a quad in UV space (0.1.4). Metal and gloss
  are zeroed on the bake's copy because a lone directional light with no reflections draws metal black.
- **Flat bake**: the main texture, placed by the material's tiling and offset, times the main colour
  (light); that times the shade colour, or 0.7 grey without one (dark). For shaders a UV-space render
  can't draw: shells (fur), screen effects, view-dependent matcaps, scrolling textures.
- **Empty-bake check**: a game bake (other than body and face) that shows under a tenth of what the flat
  bake of the same material shows, with the flat bake showing over 5%, is replaced by the flat bake and
  reported (`bake_fallback`). A black or transparent texture gives nothing to compare, so it's kept.
- **Texture Roles**: KK's names first (`_MainTex` main, `_NormalMap` normal, `_overtex*` overlay...); for
  a family KKBP doesn't model, the family's main texture and normal map take `main` and `normal` when
  no earlier property took them. Every other texture keeps its raw name with no role.

## Outlines

KKUTS, KKUSS, Rinfu's stocking shader, IBL and TCP2 draw an outline pass in the game. In Blender KKBP's
Outlines hook gives every outfit part its own outline (a Solidify shell), so the game's outline must not
reach the bake: the bake turns the `OUTLINE` pass off, its quad faces the camera (outline passes cull
front faces), and the family's outline width is zeroed on the bake's copy, so a game outline can't be
drawn into the texture as well. One outline, KKBP's, results.

## Other compatibility rules

- **Hair accessories**: an accessory carrying a `ChaCustomHairComponent` (ao_hair items, hair mods on
  accessory slots), or drawn with a hair shader (`KKUTShair`, `KKUSShair`, `main_hair_low`...), gets the
  `hair` Material Role, and its bones the `hair` group.
- **Implanted bones** (ModBoneImplantor): a mod item's `BoneImplantProcess.trfSrc` and its children
  live under a body bone while the item is worn. They stay the item's: keyed and recorded with its
  Outfit, parented to the body bone, resting at the clothes' bind pose. Any other skin bone the skeleton
  walk didn't record is added with its ancestors (`late_bone`), so no weight is dropped; weight that
  still can't be kept (a null bone) is reported (`dropped_weights`).
- **Runtime mesh plugins**: the capture reads the renderer's live `sharedMesh` (ObjImport's runtime
  meshes, BlendShapeCreator's added shapes), the live materials (ChaAlphaMask's body alpha mask), and
  textures plugins set through a renderer's property block. Blend shape weights a plugin set
  (ClothingBlendShape) are sampled every frame by the bake and applied per renderer in Blender
  (`blender_addon/kk2blender/shapes.py`), and the weights set at export are noted on the mesh's entry in the bundle's
  `kk2blender.json` (`blend_shape_weights`).

- **Accessories worn twice in the same place** (add-on 0.1.14): a card can put the same accessory mesh
  on two slots at the same spot, each copy with a texture that cuts away all but its own patch (a cape
  with "PA" on one copy and "15" on the other). The game clips every cut-out pixel in all passes, so the
  patches never overlap. EEVEE shades dithered materials where their depth equals the depth prepass's,
  so of two coplanar copies the one shaded last paints its clipped pixels (black in KKBP's light and dark
  bakes) over the other's patch. The add-on finds parts whose vertices coincide, one of them cut out,
  and lifts every copy after the first 0.2 mm per copy along its normals with a Displace modifier
  ("KK2Blender coplanar lift", after the armature and cloth cache, before KKBP's outline shell). The
  export is unchanged; re-import to get it.

- **Hidden hair parts' outlines** (add-on 0.1.15): a part the game doesn't draw (a hair piece a card
  switches off, keyed per frame by the bake) is hidden through KKBP's `hidden` parameter, and now its
  outline copy on KKBP's Solidify shell too (`outlines.copies_of`); before, the shell kept drawing the
  part's silhouette in black (strands across the face and eye, a black triangle by the headphones).
- **Studio's point and spot lights on xukmi shaders** (add-on 0.1.15, `vertex_lights.py`): xukmi's
  shaders (`_DisablePointLights` off) add up to four of the scene's point lights through Unity's vertex
  light slots: each light's colour times a ramp of its N.L, inside its range (Unity's attenuation only
  gates it), is added to the main light before the shading term
  `(main + vertex lights) * 0.6 + custom ambient`. KKBP's light/dark bake was rendered under a lone white
  light, so the add-on multiplies both bakes of every xukmi material by
  `1 + 0.6 (main - 1 + vertex lights) / (0.6 + custom ambient)`, drawn by the node group
  "KK2Blender Studio lights (xukmi)". The lights reach it through scene properties (`kk2b_vl<i>_pos`,
  `_col`, `_atten`, `kk2b_vl_main`) keyed per frame from the bake and read with View Layer Attribute
  nodes. KK's own shaders take no point lights and are left alone. Spot lights are drawn as point lights
  (as Unity does in a vertex slot). Re-import to get it; no new export is needed.
- **Character light toon split** (built, off): KKBP's light/dark threshold is passed everywhere by the
  lighting presets' world, so the dark bake rarely shows. `vertex_lights` can draw the game's split from
  Studio's character light instead (`TOON_SPLIT`), but the recorded light direction lit the wrong side in
  the audit scene (the game seems to aim it relative to the camera), so it stays off.
- **Matcap shaders** (add-on 0.1.16, `matcap.py`): MaterialEditor's BetterMatcap (and any non-xukmi
  shader named "matcap" with a `_Matcap` texture) draws a black Standard surface plus, as emission, the
  `_Matcap` texture at `saturate(r.xy / (2 sqrt(r.x^2 + r.y^2 + (r.z + 1)^2)) + 0.5)`, with
  `r = reflect(view-space position, view-space normal)` (the position is not normalised). KKBP's bake
  holds only the matcap's flat average, so the add-on draws the lookup with nodes (Vector Transform to
  camera space with Z flipped: Blender's camera space looks down +Z, Unity's view space down -Z) and
  feeds both the Light and Dark inputs with the light bake times matcap / the bake's average: the part
  shows the matcap and stays unlit, as in the game. Outline copies are left alone. Re-import to get it;
  no new export is needed.
- **Hidden frames are not material changes** (add-on 0.1.15): a renderer's hidden frames come as NaN in
  the bake's material channels; they hold the last value (`look.held_rows`) instead of being reported as a
  change no KKBP parameter can take.

## The export self-check

Every export writes `diagnostics.json` and `diagnostics.txt` into the export folder and the summary to
the BepInEx log: per character, the shaders KKBP doesn't model and how each was mapped (family, bake,
Blend Mode, material count), and counts with an example of: renderers left out, dropped skin weights,
added (late) bones, implanted bones, bind pose and bone count mismatches, failed and replaced bakes,
unreadable textures, mapped materials without a main texture, head/body materials without a role,
Material Editor copies, property-block textures, and plugin-set blend shape weights.
