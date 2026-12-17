using System.Collections.Generic;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// Records everything in the scene that isn't a character, per frame, into one TrackSet:
    /// <list type="bullet">
    /// <item>"camera": the rendering camera's world matrix, then vertical FOV (degrees), near, far,
    /// orthographic (0/1) and orthographic size: 17 floats.</item>
    /// <item>"item:&lt;key&gt;": a Studio item's world matrix, whether it shows, and its Alpha (Studio's
    /// slider or the Timeline's; it fades only the item's alpha renderers): 14 floats.</item>
    /// <item>"item:&lt;key&gt;:bone:&lt;path&gt;": bones of skinned or animated items, relative to the item.</item>
    /// <item>"item:&lt;key&gt;:vis": one bool per renderer of the item (PropExporter.Renderers order):
    /// renderer.enabled and its GameObject active, so parts an item option hides (or a plugin switches
    /// off) follow the game.</item>
    /// <item>"item:&lt;key&gt;:mat": the item's Studio material settings: color[0..7] RGBA, emission RGBA,
    /// emission power, light cancel, line colour RGBA, line width: 43 floats.</item>
    /// <item>"map:&lt;n&gt;:vis": per renderer of exported map part n, the same bools.</item>
    /// <item>"light:&lt;n&gt;": every Unity light: world matrix, RGB, intensity, range, spot angle,
    /// enabled, shadow strength: 20 floats.</item>
    /// <item>"folder:&lt;key&gt;": a Studio folder's world matrix and visibility.</item>
    /// <item>"folder:&lt;key&gt;:text": a Text Plugin text's visibility and colour (r, g, b, a).</item>
    /// <item>"map": the map root's world matrix and whether it shows.</item>
    /// </list>
    /// </summary>
    internal sealed class SceneSampler
    {
        private readonly TrackSet tracks = new TrackSet();
        private readonly List<OCIItem> items = new List<OCIItem>();
        private readonly List<OCIFolder> folders = new List<OCIFolder>();
        private readonly Dictionary<OCIFolder, TextMesh> folderTexts = new Dictionary<OCIFolder, TextMesh>();
        private readonly List<OCICamera> cameras = new List<OCICamera>();
        private readonly Dictionary<OCIItem, PathTable> itemBones = new Dictionary<OCIItem, PathTable>();
        private readonly SortedDictionary<int, Light> lights = new SortedDictionary<int, Light>();
        private readonly Dictionary<Light, int> lightIds = new Dictionary<Light, int>();
        private readonly StableIds lightNumbers = new StableIds();
        private readonly JsonObject lightInfo = new JsonObject();
        private readonly Dictionary<Light, OCILight> studioLights = new Dictionary<Light, OCILight>();
        private readonly float[] matrix = new float[12];
        private readonly List<Transform> buffer = new List<Transform>();
        private readonly Dictionary<OCIItem, Renderer[]> itemRenderers = new Dictionary<OCIItem, Renderer[]>();
        private readonly List<Renderer[]> mapRenderers = new List<Renderer[]>();
        private readonly MaterialSampler itemMaterials = new MaterialSampler();

        // Particle systems on items and the map ("particles:..." channels) and the static settings of
        // particles and item dynamic bones (header "particles", "dynamic_bones").
        private sealed class Emitter
        {
            public string channel;
            public ParticleSystem system;
        }

        private List<Emitter> emitters;
        private readonly JsonObject particleInfo = new JsonObject();
        private readonly JsonObject itemDynamicBones = new JsonObject();
        private readonly HashSet<string> settingsWritten = new HashSet<string>();
        private readonly Dictionary<int, string> particleTextures = new Dictionary<int, string>();

        /// <summary>The export folder (particle textures go to particles/), set by ExportJob before the bake.</summary>
        public string Folder { get; set; }

        /// <summary>The camera's look per frame ("effects"), set by ExportJob before the bake.</summary>
        public EffectsCapture Effects { get; set; }

        /// <summary>What plays per frame ("audio:&lt;n&gt;"), set by ExportJob before the bake.</summary>
        public AudioCapture Audio { get; set; }

        /// <summary>The map parts MapExporter wrote, in its order (their renderers' visibility is sampled).</summary>
        public void SetMapParts(IList<Transform> parts)
        {
            mapRenderers.Clear();
            if (parts == null)
            {
                return;
            }
            foreach (var t in parts)
            {
                mapRenderers.Add(t != null ? PropExporter.Renderers(t) : new Renderer[0]);
            }
        }

        public SceneSampler(IEnumerable<ObjectCtrlInfo> objects)
        {
            foreach (var o in objects)
            {
                var item = o as OCIItem;
                if (item != null && item.objectItem != null)
                {
                    items.Add(item);
                    itemRenderers[item] = PropExporter.Renderers(item.objectItem.transform);
                    if (NeedsBones(item))
                    {
                        itemBones[item] = new PathTable(item.objectItem.transform);
                    }
                }
                var folder = o as OCIFolder;
                if (folder != null && folder.objectItem != null)
                {
                    folders.Add(folder);
                }
                var cam = o as OCICamera;
                if (cam != null && cam.objectItem != null)
                {
                    cameras.Add(cam);
                }
                var light = o as OCILight;
                if (light != null && light.light != null)
                {
                    studioLights[light.light] = light;
                }
            }
        }

        public TrackSet Tracks { get { return tracks; } }

        public IList<OCIItem> Items { get { return items; } }

        /// <summary>Items whose shape moves: skinned meshes, an Animator, FK or dynamic bones.</summary>
        private static bool NeedsBones(OCIItem item)
        {
            if (item.animator != null || (item.dynamicBones != null && item.dynamicBones.Length > 0))
            {
                return true;
            }
            if (item.itemInfo != null && item.itemInfo.enableFK)
            {
                return true;
            }
            return item.objectItem.GetComponentInChildren<SkinnedMeshRenderer>(true) != null;
        }

        private int CurrentFrame;

        public void Sample(int frame)
        {
            CurrentFrame = frame;
            tracks.BeginFrame(frame);
            SampleCamera();
            SampleStudioCameras();
            SampleItems();
            SampleFolders();
            SampleLights();
            SampleMap();
            if (Effects != null)
            {
                tracks.Put("effects", "effects", Effects.Sample());
            }
            if (Audio != null)
            {
                Audio.Sample(tracks);
            }
            SampleParticles();
        }

        /// <summary>
        /// "particles:item:&lt;key&gt;:&lt;path&gt;" and "particles:map:&lt;path&gt;": every particle system below a
        /// Studio item or the map, per frame: world matrix, emitting (playing and emitting), live particle
        /// count, shown. Its settings go to the header once ("particles").
        /// </summary>
        private void SampleParticles()
        {
            if (emitters == null)
            {
                FindEmitters();
            }
            foreach (var e in emitters)
            {
                var ps = e.system;
                if (ps == null)
                {
                    continue;
                }
                var r = new float[15];
                Space.Matrix(ps.transform.localToWorldMatrix, r, 0);
                r[12] = ps.isPlaying && ps.isEmitting ? 1f : 0f;
                r[13] = ps.particleCount;
                r[14] = ps.gameObject.activeInHierarchy ? 1f : 0f;
                tracks.Put(e.channel, "emitter", r);
            }
        }

        private void FindEmitters()
        {
            emitters = new List<Emitter>();
            foreach (var item in items)
            {
                if (item.objectItem == null)
                {
                    continue;
                }
                var root = item.objectItem.transform;
                string prefix = "item:" + item.objectInfo.dicKey;
                AddEmitters(root, "particles:" + prefix + ":", prefix);
                PathTable bones;
                if (item.dynamicBones != null && item.dynamicBones.Length > 0 && itemBones.TryGetValue(item, out bones))
                {
                    try
                    {
                        PhysicsCapture.DynamicBones(root, t => IsUnder(t, root) ? bones.Name(t) : "world:" + FullPath(t), itemDynamicBones, prefix + ":dynbone:");
                    }
                    catch (System.Exception ex)
                    {
                        Plugin.Log.LogWarning("Dynamic bone settings of " + prefix + " couldn't be read: " + ex.Message);
                    }
                }
            }
            var map = Map.Instance;
            if (map != null && map.mapRoot != null)
            {
                AddEmitters(map.mapRoot.transform, "particles:map:", "map");
            }
        }

        private void AddEmitters(Transform root, string prefix, string owner)
        {
            var seen = new Dictionary<string, int>();
            foreach (var ps in root.GetComponentsInChildren<ParticleSystem>(true))
            {
                string path = Space.PathBelow(ps.transform, root);
                int n;
                seen.TryGetValue(path, out n);
                seen[path] = n + 1;
                string channel = prefix + path + (n > 0 ? "#" + (n + 1) : "");
                emitters.Add(new Emitter { channel = channel, system = ps });
                try
                {
                    var info = PhysicsCapture.Particles(ps, t => Space.PathBelow(t, root));
                    info.Set("owner", owner);
                    info.Set("texture_file", ParticleTexture(ps));
                    particleInfo.Set(channel, info);
                }
                catch (System.Exception e)
                {
                    Plugin.Log.LogWarning("Particle settings of " + channel + " couldn't be read: " + e.Message);
                }
            }
        }

        /// <summary>The particle material's main texture as particles/tex_NNN.png (once per texture), or null.</summary>
        private string ParticleTexture(ParticleSystem ps)
        {
            var r = ps.GetComponent<ParticleSystemRenderer>();
            var mat = r != null ? r.sharedMaterial : null;
            var tex = mat != null && mat.HasProperty("_MainTex") ? mat.mainTexture : null;
            if (tex == null || Folder == null || tex.width <= 0 || tex.height <= 0)
            {
                return null;
            }
            string file;
            if (particleTextures.TryGetValue(tex.GetInstanceID(), out file))
            {
                return file;
            }
            file = "particles/tex_" + particleTextures.Count.ToString("000") + ".png";
            particleTextures[tex.GetInstanceID()] = file;
            try
            {
                System.IO.Directory.CreateDirectory(System.IO.Path.Combine(Folder, "particles"));
                var read = Character.TextureCapture.ReadBack(tex, tex.width, tex.height, false);
                System.IO.File.WriteAllBytes(System.IO.Path.Combine(Folder, file), read.EncodeToPNG());
                Object.DestroyImmediate(read);
                return file;
            }
            catch (System.Exception e)
            {
                Plugin.Log.LogWarning("Particle texture " + tex.name + " couldn't be read: " + e.Message);
                return null;
            }
        }

        private JsonObject NewEntries(JsonObject all)
        {
            var o = new JsonObject();
            foreach (System.Collections.DictionaryEntry kv in all)
            {
                if (settingsWritten.Add((string)kv.Key))
                {
                    o.Set((string)kv.Key, kv.Value);
                }
            }
            return o;
        }

        private void SampleCamera()
        {
            var cam = Camera.main;
            if (cam == null)
            {
                return;
            }
            var r = new float[17];
            Space.Matrix(cam.transform.localToWorldMatrix, r, 0);
            r[12] = cam.fieldOfView;
            r[13] = cam.nearClipPlane;
            r[14] = cam.farClipPlane;
            r[15] = cam.orthographic ? 1f : 0f;
            r[16] = cam.orthographicSize;
            tracks.Put("camera", "camera", r);
        }

        /// <summary>
        /// "camera_target": the point Studio's camera orbits and its distance to it, which is also where
        /// Studio's depth of field focuses: target x, y, z, distance.
        /// "studiocam:&lt;key&gt;": each camera object placed in Studio: world matrix, shown, active.
        /// </summary>
        private void SampleStudioCameras()
        {
            var studio = Singleton<Studio.Studio>.Instance;
            if (studio != null && studio.cameraCtrl != null)
            {
                var data = studio.cameraCtrl.Export();
                if (data != null)
                {
                    tracks.Put("camera_target", "target", new[] { data.pos.x, data.pos.y, data.pos.z, Mathf.Abs(data.distance.z) });
                }
            }
            foreach (var cam in cameras)
            {
                if (cam.objectItem == null)
                {
                    continue;
                }
                var r = new float[14];
                Space.Matrix(cam.objectItem.transform.localToWorldMatrix, r, 0);
                r[12] = cam.objectItem.activeInHierarchy ? 1f : 0f;
                r[13] = cam.cameraInfo != null && cam.cameraInfo.active ? 1f : 0f;
                tracks.Put("studiocam:" + cam.objectInfo.dicKey, "matrix_vis_active", r);
            }
        }

        private void SampleItems()
        {
            foreach (var item in items)
            {
                if (item.objectItem == null)
                {
                    continue;
                }
                var t = item.objectItem.transform;
                var r = new float[14];
                Space.Matrix(t.localToWorldMatrix, r, 0);
                r[12] = item.objectItem.activeInHierarchy ? 1f : 0f;
                r[13] = item.itemInfo != null ? item.itemInfo.alpha : 1f;
                string key = "item:" + item.objectInfo.dicKey;
                tracks.Put(key, "matrix_vis_alpha", r);
                Renderer[] rends;
                if (itemRenderers.TryGetValue(item, out rends) && rends.Length > 0)
                {
                    tracks.Put(key + ":vis", "bools", Visibility(rends));
                    // Renderer Editor and item options can switch shadow casting: cast mode + 4 x receive.
                    tracks.Put(key + ":shadow", "shadow_modes", ShadowModes(rends));
                    // Every material value the game or Material Editor changes, per renderer and slot
                    // ("mat:item:<key>:<renderer>:<slot>", layout in the header's "materials").
                    for (int ri = 0; ri < rends.Length; ri++)
                    {
                        if (rends[ri] != null)
                        {
                            itemMaterials.Sample(tracks, CurrentFrame, rends[ri], key + ":" + ri);
                        }
                    }
                }
                if (item.itemInfo != null)
                {
                    tracks.Put(key + ":mat", "item_material", ItemMaterial(item.itemInfo));
                }

                PathTable bones;
                if (itemBones.TryGetValue(item, out bones))
                {
                    Matrix4x4 toItem = t.worldToLocalMatrix;
                    buffer.Clear();
                    t.GetComponentsInChildren(true, buffer);
                    foreach (var b in buffer)
                    {
                        if (b == t)
                        {
                            continue;
                        }
                        Space.Matrix(toItem * b.localToWorldMatrix, matrix, 0);
                        tracks.Put(key + ":bone:" + bones.Name(b), "matrix", matrix);
                    }
                    SampleItemSkins(item, key);
                }
            }
        }

        private static float[] Visibility(Renderer[] rends)
        {
            var v = new float[rends.Length];
            for (int i = 0; i < rends.Length; i++)
            {
                v[i] = PropExporter.Shows(rends[i]) ? 1f : 0f;
            }
            return v;
        }

        /// <summary>Per renderer: shadow casting mode (0 off, 1 on, 2 two-sided, 3 shadows only) + 4 when it
        /// receives shadows.</summary>
        public static float[] ShadowModes(Renderer[] rends)
        {
            var v = new float[rends.Length];
            for (int i = 0; i < rends.Length; i++)
            {
                v[i] = rends[i] == null ? 1f : (float)(int)rends[i].shadowCastingMode + (rends[i].receiveShadows ? 4f : 0f);
            }
            return v;
        }

        public const int ItemMaterialWidth = 43;

        /// <summary>What Studio (or the Timeline) set for the item's look this frame; ItemComponent.UpdateColor
        /// puts these on its materials.</summary>
        private static float[] ItemMaterial(OIItemInfo info)
        {
            var r = new float[ItemMaterialWidth];
            for (int i = 0; i < 8; i++)
            {
                var c = info.color != null && i < info.color.Length ? info.color[i] : Color.white;
                r[i * 4] = c.r;
                r[i * 4 + 1] = c.g;
                r[i * 4 + 2] = c.b;
                r[i * 4 + 3] = c.a;
            }
            r[32] = info.emissionColor.r;
            r[33] = info.emissionColor.g;
            r[34] = info.emissionColor.b;
            r[35] = info.emissionColor.a;
            r[36] = info.emissionPower;
            r[37] = info.lightCancel;
            r[38] = info.lineColor.r;
            r[39] = info.lineColor.g;
            r[40] = info.lineColor.b;
            r[41] = info.lineColor.a;
            r[42] = info.lineWidth;
            return r;
        }

        private Mesh skinBake;

        /// <summary>"item:&lt;key&gt;:skin:&lt;n&gt;": an animated item's skinned meshes, every vertex every frame, in
        /// the renderer's own space (no scale) with X mirrored like the props' glb, so Blender can play them
        /// back as a point cache on the prop's mesh (matched by _KK_MESH and _KK_VERTEX).</summary>
        private void SampleItemSkins(OCIItem item, string key)
        {
            var skins = item.objectItem.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            if (skins.Length == 0)
            {
                return;
            }
            if (skinBake == null)
            {
                skinBake = new Mesh();
            }
            for (int i = 0; i < skins.Length; i++)
            {
                var smr = skins[i];
                if (smr.sharedMesh == null)
                {
                    continue;
                }
                smr.BakeMesh(skinBake);
                var v = skinBake.vertices;
                var r = new float[v.Length * 3];
                for (int k = 0; k < v.Length; k++)
                {
                    r[k * 3] = -v[k].x;
                    r[k * 3 + 1] = v[k].y;
                    r[k * 3 + 2] = v[k].z;
                }
                tracks.Put(key + ":skin:" + i, "points", r);
            }
        }

        private void SampleFolders()
        {
            foreach (var folder in folders)
            {
                if (folder.objectItem == null)
                {
                    continue;
                }
                var r = new float[13];
                Space.Matrix(folder.objectItem.transform.localToWorldMatrix, r, 0);
                r[12] = folder.objectItem.activeInHierarchy ? 1f : 0f;
                tracks.Put("folder:" + folder.objectInfo.dicKey, "matrix_vis", r);
                // Text Plugin shows and hides the text itself (its folder's own object stays active).
                TextMesh text;
                if (!folderTexts.TryGetValue(folder, out text))
                {
                    text = TextExporter.Find(folder);
                    folderTexts[folder] = text;
                }
                if (text != null)
                {
                    var tr = new float[5];
                    TextExporter.Sample(text, tr);
                    tracks.Put("folder:" + folder.objectInfo.dicKey + ":text", "vis_rgba", tr);
                }
            }
        }

        private void SampleLights()
        {
            // New lights can appear (a map load, an item with a light), so look every frame.
            foreach (var l in Object.FindObjectsOfType<Light>())
            {
                if (!lightIds.ContainsKey(l))
                {
                    // A resumed bake gives a light the number the earlier segments gave it.
                    int id = lightNumbers.Take(LightKey(l));
                    lights[id] = l;
                    lightIds[l] = id;
                    lightInfo.Set("light:" + id, DescribeLight(l));
                }
            }
            foreach (var kv in lights)
            {
                int i = kv.Key;
                var l = kv.Value;
                if (l == null)
                {
                    continue;
                }
                var r = new float[20];
                Space.Matrix(l.transform.localToWorldMatrix, r, 0);
                r[12] = l.color.r;
                r[13] = l.color.g;
                r[14] = l.color.b;
                r[15] = l.intensity;
                r[16] = l.range;
                r[17] = l.spotAngle;
                r[18] = l.enabled && l.gameObject.activeInHierarchy ? 1f : 0f;
                r[19] = l.shadows == LightShadows.None ? 0f : l.shadowStrength;
                tracks.Put("light:" + i, "light", r);
            }
        }

        private static string LightKey(Light l)
        {
            return FullPath(l.transform) + "|" + l.type.ToString().ToLowerInvariant() + "|" + l.name;
        }

        /// <summary>A resumed bake: the scene header of the segments already written (lights and item
        /// materials keep their numbers and texture lists).</summary>
        public void Restore(IDictionary<string, object> header)
        {
            if (header == null)
            {
                return;
            }
            var saved = header.ContainsKey("lights") ? header["lights"] as IDictionary<string, object> : null;
            if (saved != null)
            {
                foreach (var kv in saved)
                {
                    int id;
                    var info = kv.Value as IDictionary<string, object>;
                    if (info == null || !kv.Key.StartsWith("light:") || !int.TryParse(kv.Key.Substring(6), out id))
                    {
                        continue;
                    }
                    lightInfo.Set(kv.Key, kv.Value);
                    lightNumbers.Seed(info["path"] + "|" + info["type"] + "|" + info["name"], id);
                }
            }
            if (header.ContainsKey("materials"))
            {
                itemMaterials.Restore(header["materials"] as IDictionary<string, object>);
            }
        }

        private JsonObject DescribeLight(Light l)
        {
            var info = new JsonObject()
                .Set("name", l.name)
                .Set("type", l.type.ToString().ToLowerInvariant())
                .Set("path", FullPath(l.transform))
                .Set("culling_mask", l.cullingMask)
                .Set("render_mode", l.renderMode.ToString());
            OCILight oci;
            if (studioLights.TryGetValue(l, out oci))
            {
                info.Set("owner", "studio_light");
                info.Set("key", oci.objectInfo.dicKey);
            }
            else if (IsUnder(l.transform, Camera.main != null ? Camera.main.transform : null))
            {
                // Studio's character light follows the camera.
                info.Set("owner", "camera");
            }
            else if (Map.Instance != null && IsUnder(l.transform, Map.Instance.mapRoot != null ? Map.Instance.mapRoot.transform : null))
            {
                info.Set("owner", "map");
            }
            else
            {
                info.Set("owner", "other");
            }
            return info;
        }

        private void SampleMap()
        {
            var map = Map.Instance;
            if (map == null || map.mapRoot == null)
            {
                return;
            }
            var r = new float[13];
            Space.Matrix(map.mapRoot.transform.localToWorldMatrix, r, 0);
            r[12] = map.mapRoot.activeInHierarchy ? 1f : 0f;
            tracks.Put("map", "matrix_vis", r);
            for (int i = 0; i < mapRenderers.Count; i++)
            {
                if (mapRenderers[i].Length > 0)
                {
                    tracks.Put("map:" + i + ":vis", "bools", Visibility(mapRenderers[i]));
                }
            }
        }

        private static bool IsUnder(Transform t, Transform parent)
        {
            if (parent == null)
            {
                return false;
            }
            for (var p = t; p != null; p = p.parent)
            {
                if (p == parent)
                {
                    return true;
                }
            }
            return false;
        }

        private static string FullPath(Transform t)
        {
            return Space.PathBelow(t, null);
        }

        public JsonObject Header()
        {
            return new JsonObject()
                .Set("subject", "scene")
                .Set("camera_layout", "matrix[12],fov_deg,near,far,orthographic,ortho_size")
                .Set("camera_target_layout", "x,y,z,distance")
                .Set("light_layout", "matrix[12],r,g,b,intensity,range,spot_angle,enabled,shadow_strength")
                .Set("item_material_layout", "color[8]rgba,emission_rgba,emission_power,light_cancel,line_color_rgba,line_width")
                .Set("effects_layout", EffectsCapture.Layout)
                .Set("audio_layout", AudioCapture.Layout)
                .Set("audio", Audio != null ? Audio.Header() : new JsonObject())
                .Set("materials", itemMaterials.Header())
                .Set("lights", lightInfo)
                .Set("emitter_layout", "matrix[12],emitting,particle_count,shown")
                .Set("particles", NewEntries(particleInfo))
                .Set("dynamic_bones", NewEntries(itemDynamicBones));
        }
    }
}
