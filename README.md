# KK2Blender

One-click pipeline from **Koikatsu CharaStudio** to **Blender**: press **Export All** in Studio,
press **Import All** in Blender, render. The Blender scene matches the Studio scene: characters with
their outfits, Timeline animation with hair and skirt physics and facial expressions, outfit changes
during the animation, props, camera and lights, with automatic lighting and render settings.

Status: **v0.1, first version, not yet tested in the game.** The Blender side is tested end to end
against the real KKBP importer (see [Testing](#testing)); the Studio plugin builds against the game's
assemblies and waits for its first run in Studio.

## How it works

```
CharaStudio                      export folder                     Blender 5.2+
[Export All] ──► cards/c00.png   (each character's card)          [Import All]
             ──► tracks/*.k2t    (every frame: all bones,          ├─ KKBP imports each character
                                  faces, outfits, props,           ├─ bones, expressions, outfit
                                  lights, camera)                  │  visibility, eye looks keyed
             ──► scene.json      (what is in the scene)            ├─ camera, lights, props, map
             ──► meshes/         (KKBP bundle per character,       ├─ lighting preset
                                  all outfits)                     └─ render preset
```

The plugin doesn't re-implement the game: it plays the scene with a fixed frame rate and records the
game's own result every frame (the same idea as VideoExport, without rendering images). Physics,
IK, KKPE, ABMX, joint corrections and expressions are all captured as the game computed them.
Character meshes are written in Studio as [KKBP](https://github.com/kkbp-dev/kkbp) Export Bundles by our
own exporter, and KKBP imports them with its materials and shaders ([docs/character-bundles.md](docs/character-bundles.md)).

Details: [docs/design.md](docs/design.md), file format: [docs/bake-format.md](docs/bake-format.md).

## Install

Game side (Windows, KK with HF Patch):

1. `KK2Blender.Studio.dll` into `Koikatu\BepInEx\plugins\KK2Blender\`.
2. Optional: KKBP's exporter `KKBP.Exporter.KK.dll` (from the `kkbp-exporters-*.zip` of a
   [KKBP release](https://github.com/kkbp-dev/kkbp/releases)) into `Koikatu\BepInEx\plugins\KKBP\`. Only
   used as a fallback when no character could be exported in Studio.

Blender side (5.2 or later, Windows or Linux):

1. Install the KKBP extension zip (`kkbp-*.zip`), **v2026.12.21 or newer** (add-on 0.1.27+ checks it at import
   and stops with a message on an older KKBP).
2. Install the KK2Blender extension zip. It ships the Pillow wheels KKBP needs, which Blender installs
   with it (restart Blender once afterwards).
3. Optional: build a map library with [kkbp-maps](https://github.com/kkbp-dev/kkbp-maps) and add it
   as an asset library; Import All then links the scene's map.

## Use

1. In CharaStudio, open the scene, click the KK2Blender toolbar button (or Ctrl+Shift+E) and press
   **Export All**. It records the Timeline (or a set length without one) at the chosen frame rate.
   The character meshes (every outfit) are written at the end, in Studio.
2. In Blender: File > Import > KK2Blender scene, pick the export's `scene.json`.
3. Render, or headless:

   ```
   blender -b --python render/render.py -- --import <export folder> --preset final --lighting studio
   ```

   Frames that are already rendered are skipped, so a stopped render resumes. With ffmpeg on PATH the
   frames are joined into an mp4.

Lighting presets: **Studio lights** (default: Studio's own lights as real Blender lights, Unity's
ambient light as the world), **Soft anime**, **Cinematic**, **Daylight**. Render presets: Preview, Final (EEVEE 1080p: 32 samples, shadow resolution 0.5, since 0.1.25), Final HQ (64 samples, full shadow resolution: the old Final, 3-6x slower), Final 4K, Cycles. EEVEE updates its shadow maps on every sample, so on a busy Studio scene the shadows were ~80% of a frame; 0.1.25's Final renders such a frame 3-6x faster with slightly softer shadow edges.

**Endfield look** (0.1.9, KK2Blender > Endfield look > Apply): an Arknights: Endfield style toon layer over
every KKBP character, ported from the Talos Shader Tech Preview's character shading. It reads ramps, the
face SDF and the grade LUT from your own Talos install (the **Talos folder** setting); none are shipped.
Details, what is 1:1 and what is approximated: [docs/endfield-look.md](docs/endfield-look.md).

**Long exports** (Studio 0.1.10): the bake is written in 30 s segments with lossless compression
(a channel that never changes is stored once; moving ones as XOR deltas without zero bytes; Blender
restores every bit). An export that stops (disk full, crash, Cancel) continues from the last finished
segment the next time you press Export All on the same scene with the same settings; free disk space is
checked before and during the export. Turn off **Record Unity cloth vertices** to make exports with
simulated skirts much smaller (and simulate the cloth in Blender instead).

**Optional in Blender** (add-on 0.1.12, all off by default): subdivision smoothing, motion blur and
volumetric fog under *Blender enhancements*; and, experimental, Blender cloth, bone physics (hair,
skirts, chest) and particle effects instead of the recorded game result, switchable per garment or chain
and back at any time from the panel. Details: [docs/bake-format.md](docs/bake-format.md#add-on-options-0112).

**Colour grading and subtitles** (Studio 0.1.11, add-on 0.1.13): the camera's grading is rebuilt the way
the game draws it, in the game's order: the post processing stack's grading (exposure, contrast,
saturation, filter, channel mixer, Neutral tonemapper) baked into a LUT as the stack bakes it, then Amplify
Color's linear-space pass (its encode, the LUT, its decode) instead of a gamma-space look-up, so strong
contrast no longer crushes shadows to black or blows out highlights. Text Plugin subtitles are drawn
with the game's own font at export and shown in Blender where and when the game shows them; exports from
older Studio versions get the text in a Blender font, left hidden.

**Accessories worn twice in one place** (add-on 0.1.14): when a card wears the same accessory mesh on
two slots at the same spot, each cut out to its own patch (a cape lettered "PA" on one copy and "15" on
the other), EEVEE no longer paints one copy's clipped pixels over the other as a flat black panel: the
copies after the first are lifted a fraction of a millimetre apart. Re-import the scene to get it; no
new export is needed.

**Studio's lights and hidden hair parts** (add-on 0.1.15): Studio's point lights now tint
characters drawn with xukmi's shaders as in the game (a purple light gives purple-pink undersides), and a
hair part the game hides no longer leaves its black outline behind across the face. Re-import the scene
to get it; no new export is needed.

**Matcap accessories** (add-on 0.1.16): parts a card draws with MaterialEditor's BetterMatcap shader (a
metal headphone frame, chrome trims) now show their matcap as the game does: a lit metal sphere picture
looked up by the view, unlit, instead of KKBP's one flat average colour, which the grading took to black.
Re-import the scene to get it; no new export is needed.

**Long clips** (add-on 0.1.17): animated props and Unity cloth are no longer decoded whole. Their
per-vertex channels are streamed a block of frames at a time into the point cache, and each distinct
pose is stored once (a prop that loops, holds or sits hidden repeats a few poses for thousands of
frames); a keyed frame number on the Mesh Cache modifier plays each frame's pose, so every frame
shows exactly the positions it did before. A ten-minute scene that needed over 29 GB of memory (and
would have written about 70 GB of caches) now imports in a few gigabytes with a few gigabytes of
caches. With motion blur switched on at import the caches are laid out so blur between any two
frames is as before; otherwise a frame where a loop starts over shows without blur from the frame
before. Re-import the scene to get it; no new export is needed.

**Brightness, vignette, sound, subtitles** (add-on 0.1.17, Studio 0.1.12): Studio's spot lights no
longer brighten characters drawn with xukmi's shaders. Unity hands those shaders point lights only, so a
spot light never reached them in the game; the add-on had counted it, which nearly doubled every lit
surface and clipped white hair and pale skin to white after the grading. The scene's vignette is left
out by default (Blender's version drew a hard dark oval where the game shows a barely visible falloff);
the import option Scene vignette keeps it. `tools/audio_mix.py` renders the scene's sound to a WAV the
way the sequencer strips play it, for any stretch of frames, so a part of a long clip rendered on its
own carries the sound the whole timeline has there. Studio 0.1.12 asks the game's dynamic font for every
subtitle glyph before drawing the subtitles and draws a subtitle again if the font texture was rebuilt
meanwhile: with 0.1.11 letters such as W, u, v, y, apostrophes and some kana could be missing. Re-import
for the add-on fixes; subtitles need a new export with Studio 0.1.12.

**Night maps, exposure, subtitle font** (add-on 0.1.17, Studio 0.1.13): props and maps drawn with the
add-on's toon shader now take the scene's light level, Unity's ambient light (colour x intensity, each
channel at most 1), on both their lit and shaded sides, so a night map is as dark as in the game instead
of full colour wherever it faces the light; Light Cancel items stay unlit. The import option "Props follow
the scene's light" (on) turns it off. The import option Scene exposure (stops before the grading) defaults
to 0. "Subtitles with a Blender font" writes Text Plugin subtitles with a Blender font (a CJK font when the
text needs one; extra font folders in `KK2BLENDER_FONTS`) instead of the export's pictures, for exports
whose pictures miss letters. Studio 0.1.13 draws each subtitle at a capped font size with its character
size raised to match (same geometry) and asks the font for that subtitle's glyphs only: subtitles set at a
huge font size no longer overflow the font texture. Studio 0.1.13 is untested in the game.

**Hair and shading detail** (add-on 0.1.18): white hair no longer draws as flat clipped white. xukmi's
KKP rim, which darkens the edges of every strand and fold toward the rim colour depending on the view,
is drawn (KKBP's bakes face their camera and can't hold it); the characters' toon split is on, lit by
the brightest directional light that lights them on each frame (Studio's character light or a Studio
directional light), with that light's shadows measured by an EEVEE sun linked to the characters only
("KK2Blender character light", strength 1000: it lights nothing else). Emblem meshes of tops with no
emblem chosen, which KKBP bakes solid white, are left undrawn as in the game. Subtitles written with a
Blender font are fitted inside the game's own text bounds (they were 0.7 of the game's, and a wider
Blender font no longer runs off its panel). Materials drawn by KK's own lit shaders (skin and face on
most cards) take the scene's ambient light level, which xukmi's shaders replace with their Custom
Ambient: on a night map the skin is peach with its shading instead of clipped white (inferred from the
shaders and matched to one in-game screenshot). Re-import, or run
`vertex_lights.refresh_materials()` on a scene imported with 0.1.17. The toon split needs EEVEE (Shader
to RGB). (0.1.19 replaced this lighting; see below.)

**Real lights only** (add-on 0.1.19): every light in the render is a real Blender light. Studio's and the
map's lights are built with their colour (now linear), intensity, range, spot angle and animation, the
characters get one sun keyed per frame from the brightest directional light that lights them, and the
world is Unity's ambient light; "Studio lights" is the default preset. The material-side light fakes of
0.1.15-0.1.18 are **removed**: the Studio point/spot light tint baked into xukmi materials (the purple
glow on hair, glove and sleeve edges), the "stock factor" that scaled KK's own skin and face by the
scene's ambient, and the props' "scene light" level. Toon materials now measure the real light with
EEVEE's Shader to RGB on a white diffuse, once with the surface normal and once turned to the main
light, so the game's flat light term and its light/dark split both come from Blender's lights
(`toon_lights.py`, `toon.py`). xukmi materials keep their own Custom Ambient in place of the world's, as
xukmi's shaders do. Spot lights and Studio's directional lights leave the characters out (Unity's
character shaders draw only the brightest directional light and point lights). Neither Studio's
directional lights nor the characters' sun cast shadows in Blender (inferred from the PA-15 forest and
face; see the module notes). Re-import, or run `build.refresh_lights(scenefile.open_folder(path))` on a
scene imported with an older add-on.

**Blended surfaces dithered** (add-on 0.1.20, `sorting.py`): EEVEE draws alpha-blended (BLENDED)
materials without depth, one object after another ordered by the object's origin only. Every mesh of a
character has its origin at the armature, which often stands metres from where the character is drawn,
so a character's blended hair, hair copies, veils and see-through clothes were drawn in arbitrary order
(see-through, washed-out hair) and a Studio cube held in front of the camera as a black screen could be
drawn under the characters' eyes, or over their hair. Character materials (except the face overlays:
eyes, eye whites, eyelines, eyebrows, eyelashes, eyelids, nose line, tears, gag eyes), item and map
materials and subtitles now draw DITHERED, which writes depth and is right whatever the origin. The face
overlays stay blended on the face, so with front hair that is not fully transparent the eyes and brows
are hidden behind it (KK's per-character "eyes in front of hair" setting is not exported). Re-import to
get it.

**PostProcessingEffect bloom and point-light falloff** (add-on 0.1.21, `look.py`, `effects.py`,
`staging.py`): the post processing stack's bloom is drawn as the stack draws it (soft-knee threshold,
its number of levels for the picture size, 2^(intensity / 10) - 1, its colour), before its colour
grading, with Gaussian levels standing in for its pyramid; it lifts dark pieces next to white hair the
way the game's haze does instead of leaving them for the grading to crush to black. Studio's own bloom
keeps its glare stand-in, after the grading, only when the stack's bloom is off. A Studio point light now
has a radius of a fifth of its range with soft falloff, which in EEVEE draws Unity's falloff
1 / (1 + 25 d² / range²) at every distance; 0.1.19's inverse-square light fitted at the characters'
centre lit what stood near the light many times brighter than the game (a floor light under PA-15 drew a
magenta forearm and glove). Re-import, or run `build.refresh_lights(...)` and the effects again on an
older blend.

**Additive props** (add-on 0.1.22, `item_additive.py`, `staging.py`): Studio items whose shader adds
light, such as the 色影 ("colour shadow") glow cards (`Shader Forge/main_item_studio_add`), are drawn as
the game draws them: Blend One One, no depth write, back faces culled, unlit, with the shader's own sum
(read from the game's d3d11 program): saturate(r - max(g, b)^8) x colour 1, saturate(g - b^8) x colour 2
and b x colour 3, their maximum times the item's Alpha, taken in gamma space and added over what is
behind. Before, the glb's BLEND material drew such a card as an opaque black square with a red blob (two
cards over a character's eyes hid her face). Other shaders that add (Unity's `Particles/Additive` on map
parts) add tex.rgb x tex.a x colour 1 (inferred). Re-import, or run `build.refresh_lights(...)` on an
older blend.

**Lighting presets fixed** (add-on 0.1.23, `lighting.py`, `effects.py`): since 0.1.19 the toon groups
measured the light toward the game's main light (`kk2b_main_dir` / `kk2b_prop_dir`) even when a preset
hid it, so Soft anime, Cinematic and Daylight drew no key/rim shape and their suns (in pre-0.1.19 units)
blew skin out. Now a preset keys those directions per frame to its key sun (the rig turns with the
camera), its suns are in the toon units (a Unity intensity I is a sun of 0.6 pi I), the export's colour
grading is switched out through "KK2Blender grading" Switch nodes (bloom and fog stay), and the world's
ambient curves are muted. The game's keys, world and grading are stashed and come back exactly when
"Studio lights" is applied again (pixel-identical to the import). Preset values tuned on one night scene
only.

**30 s trial render on the render board** (`tools/board/kk2b-try30.sh`, installed on the board as
`/var/lib/kk2b-render/bin/kk2b-try30`): `kk2b-try30 [export folder | export name | newest] [--dry-run]
[--res N] [--export-text] [--reimport]` imports the export with the installed add-on when it has no
`scene.blend` yet (else brings the blend to the installed add-on's lights and look), mixes the sound,
renders frames 1-900 only (fewer for a shorter clip; the range can't be changed) and writes
`/opt/m/kk2b/renders/<export>_try30s.mp4`. The board's LLM service is stopped while it runs and always
started again. `tools/board/kk2b_render_chunk.py` is the board's render pipeline it calls.

**Re-render some frames, or resume from a frame** (`tools/board/kk2b_rerender.py`, WSL command
`kk2b-rerender`; board side `tools/board/kk2b-rerender-board.sh` = `/var/lib/kk2b-render/bin/kk2b-rerender`;
install both with `tools/board/install-rerender.sh` in WSL): `kk2b-rerender <export | newest> --time 80-84`
(seconds), `--frames 2401-2520,3000` or `--from 80s [--to 120s]`, plus `--reimport`, `--res`, `--lighting`,
`--grading on|off`, `--samples`, `--engine`, `--dry-run`. It works on the chunk queue's output
(`E:\KK2Blender\renders\unity_chunks_gradingoff\<export>\sNNN.mp4`, one 900-frame export segment each):
a chunk whose every frame is asked for (and every chunk after `--from`'s first) is rendered whole exactly as
the queue does it; a chunk with only some frames asked for gets just those frames rendered, passed losslessly through the same
Blender encode as the chunk (so their colours match), and spliced in (decoded, frames replaced at the same
positions, encoded again with the chunk's own x264 settings read from the file, its audio stream copied
unchanged, frame count checked). `--join` only joins the chunks. Other chunks stay byte-identical; replaced
ones are kept in `backup/`. When all chunks exist they are joined into `<export>_full.mp4` (video stream
copied, the whole timeline's sound mixed again). Times are the frame shown then: 80s = frame 2401 at 30 fps,
80s-84s = frames 2401-2520. The board renders detached from ssh; the LLM service is stopped meanwhile and
started again. Needs an ffmpeg on WSL (`/root/kk2b_tools/ffmpeg`, fetched by the installer). Since 2026-12-29 the chunk
encode passes the rendered PNGs through unchanged (before, a fresh scene's AgX view tone-mapped them twice).

**Character cache** (add-on 0.1.26, `charcache.py`; `build.import_scene(..., character_cache=DIR)`, board
`kk2b_render_chunk.py ... char_cache DIR`, on by default in the board's `kk2b-rerender`, folder
`/opt/m/kk2b/work/char_cache/<export>`, `--no-char-cache` to turn it off): a chunked render imports the export
once per 900-frame chunk, and KKBP's character imports were ~95% of each import (~69 min for 16 characters
on the board) although they never change between chunks. The first import of an export imports each
character with KKBP alone in the still empty file and writes it to a .blend of its own
(`bpy.data.libraries.write`); every import appends them from there and runs only KK2Blender's own part
(`character.apply`). Fresh and cached imports therefore build the scene from the same appended data. The
key covers the KKBP and Blender versions, the import options and the bundle's files, so a KKBP upgrade
rebuilds the cache by itself. View-layer state a .blend doesn't keep is restored from a JSON beside it; each
append gets a new KKBP character key; node groups/images KKBP shares are shared again.
The add-on's sidebar has the same frame list for a single blend: **Render only these frames** (0.1.24)
renders just "40-50, 80s-84s" (counted from the scene's first frame) to the Output path as images.

## Known gaps

- Nothing here has run inside the game yet; the first in-game test is [docs/testing-plan.md](docs/testing-plan.md).
- Props and maps use simplified materials (a KK-like toon shader for props lit by the real lights; albedo × baked lightmap for maps).
- Material values the game animates (blush, gloss) are keyed where KKBP's material has a matching
  parameter; the import report lists the ones it couldn't place.
- The light/dark texture bakes come from the game's shaders under a plain light, so they may differ a little from KKBP's.

## Testing

| What | How |
| --- | --- |
| Track format (C#) | `dotnet test kk_plugin/tests` |
| Add-on logic | `pytest tests/python` (includes reading a file written by the C# code) |
| Add-on in Blender | `blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_tests.py` |
| Optional features in Blender | `blender -b --factory-startup --python-exit-code 1 --python tests/blender/run_extras_0_1_12.py` |
| End to end with KKBP | `KKBP_SRC=<kkbp source> blender -b --python-exit-code 1 --python tests/blender/run_kkbp_integration.py` |

The end-to-end test builds a KKBP test bundle with KKBP's own test tool, writes an export around it
as the plugin would, runs Import All with the real KKBP importer and checks that every bone's
skinning matches the game's to within 1e-4, that expressions are keyed and that a piece of clothing
comes off on the right frame. CI definition: [ci/](ci/).

## Layout

| Path | What |
| --- | --- |
| `kk_plugin/` | BepInEx plugin for CharaStudio: Export All (C#, net35) |
| `blender_addon/kk2blender/` | Blender extension: Import All, lighting and render presets |
| `render/` | Headless render script |
| `tests/` | Python and Blender tests |
| `docs/` | Design, file format, test plan |

## Credits

Built on [KKBP](https://github.com/kkbp-dev/kkbp) (used as a dependency, MIT). Learned from
[KKBridge](https://github.com/rintrint/KKBridge), [kkbp-maps](https://github.com/kkbp-dev/kkbp-maps)
and VideoExport. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

License: MIT.
