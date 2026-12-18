# Credits

All code in this repository is written for this project. No third-party code is copied or vendored.
These projects were studied for their logic and approach:

- KKBridge (rintrint): Timeline capture loop, camera access
- kkbp-dev/kkbp and the legacy KKBP importer/exporter: character export bundle, shaders, joint corrections
- kkbp-dev/kkbp-maps: map and prop libraries, game lighting
- rogerghi/kk-studio-to-blender-importer: Studio scene-card parsing, prop resolving
- VideoExport (Joan6694): fixed-frame-rate capture and per-frame physics updates
- Timeline (Joan6694): its public static API, called by reflection
- xukmi/KKShadersPlus (MIT, Copyright (c) xukmi): how its shaders add Studio's point and spot lights
  through Unity's vertex light slots (KKPVertexLights.cginc, the *VertFrag.cginc shading term). The
  behaviour is re-implemented as our own Blender node group and Python (`vertex_lights.py`, add-on
  0.1.15); no shader code is copied.
- IllusionMods/KoikatsuModdingTools (MIT, Copyright (c) 2020 IllusionMods): how MaterialEditor's
  BetterMatcap shader looks up its `_Matcap` texture (the view-space reflection and its sphere-map
  coordinate) and draws it unlit. Re-implemented as our own Blender nodes (`matcap.py`, add-on 0.1.16);
  no shader code is copied.

KKBP (MIT, Copyright (c) 2026 KKBP developers) is used as an installed dependency: its exporter runs
in the game and its importer in Blender. Its test bundle builder is used by this project's tests
from a KKBP source checkout; it is not copied here.

## Endfield look (0.1.9)

- Talos Shader Tech Preview v0.1.8 (nekochan1122, github.com/nekochan1122/TalosShader-TechPreview):
  the Endfield look's shading steps, constants and values (light rig presets, character page lights,
  the floats its plugin writes on materials, the most common material values per class) were read from
  its compiled shader programs and its Studio plugin for reference, and re-implemented here as our own
  Blender node groups and Python. No Talos code, shader, texture or other asset is included in this
  repository or its releases; `endfield_data.json` holds numbers and texture names only. The look reads
  textures from the user's own Talos install at run time.
- Arknights: Endfield is a game by Hypergryph / GRYPHLINE; nothing of the game is included.
