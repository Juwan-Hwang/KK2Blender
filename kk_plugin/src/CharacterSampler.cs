using System;
using System.Collections;
using System.Collections.Generic;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// Records one Studio character per frame into its own TrackSet:
    /// <list type="bullet">
    /// <item>"root": the character root's world matrix.</item>
    /// <item>"bone:&lt;path&gt;": every transform below the root, relative to the root. This is the game's
    /// final pose after animation, FK/IK, KKPE, joint corrections, look-at and DynamicBone physics.</item>
    /// <item>"vis:&lt;path&gt;": 1 when a renderer draws, else 0 (outfit changes, clothing states, accessories).</item>
    /// <item>"shape:&lt;path&gt;": every blend shape weight of a skinned renderer, 0..100 as the game has them.</item>
    /// <item>"face:eyes|mouth|eyebrow": per pattern, the weight (0..1) of its open and its closed shape,
    /// as the game's face controller set them this frame; this is what KKBP's expression keys need.</item>
    /// <item>"eyetex:&lt;i&gt;": texture offset and scale the eye-look controller set (pupil and highlights).</item>
    /// <item>"status", "clothes", "acc_show": the character's status values.</item>
    /// </list>
    /// Static facts (renderer owners, blend shape names, pattern counts) are collected alongside and
    /// written to the track file's header.
    /// </summary>
    internal sealed class CharacterSampler
    {
        private readonly OCIChar oci;
        private readonly ChaControl cha;
        private readonly Transform root;
        private readonly PathTable paths;
        private readonly TrackSet tracks = new TrackSet();
        private readonly JsonObject renderers = new JsonObject();
        private readonly JsonObject eyeTextures = new JsonObject();
        private readonly JsonObject facePatterns = new JsonObject();
        private readonly float[] matrix = new float[12];
        private readonly List<Transform> transformBuffer = new List<Transform>();
        private readonly List<Renderer> rendererBuffer = new List<Renderer>();

        // Channels by object, so the per-frame loop doesn't build a channel name for every bone.
        private readonly Dictionary<Transform, Channel> boneChannels = new Dictionary<Transform, Channel>();
        private readonly Dictionary<Renderer, Channel> visChannels = new Dictionary<Renderer, Channel>();
        private readonly Dictionary<Renderer, string> rendererPaths = new Dictionary<Renderer, string>();
        private readonly Dictionary<Renderer, Channel> shadowChannels = new Dictionary<Renderer, Channel>();
        private readonly MaterialSampler materials = new MaterialSampler();
        private readonly List<Cloth> clothBuffer = new List<Cloth>();

        /// <summary>Record Unity Cloth vertex positions every frame ("cloth:&lt;path&gt;"). Their settings are
        /// exported either way (header "cloth").</summary>
        public bool RecordCloth = true;

        // Static physics settings (PhysicsCapture), found as components appear; each header carries the
        // entries found since the previous one (the add-on merges segment headers).
        private readonly JsonObject clothSettings = new JsonObject();
        private readonly JsonObject dynamicBones = new JsonObject();
        private readonly HashSet<string> settingsWritten = new HashSet<string>();
        private int lastPhysicsScan = -1;

        public CharacterSampler(OCIChar oci)
        {
            this.oci = oci;
            cha = oci.charInfo;
            root = cha.transform;
            paths = new PathTable(root);
        }

        public OCIChar Oci { get { return oci; } }

        public ChaControl Cha { get { return cha; } }

        public TrackSet Tracks { get { return tracks; } }

        /// <summary>The bake's path names, shared with the character mesh export so both name transforms alike.</summary>
        public PathTable Paths { get { return paths; } }

        /// <summary>The coordinates (outfits) this character wore at any sampled frame.</summary>
        public readonly HashSet<int> UsedCoordinates = new HashSet<int>();

        public void Sample(int frame)
        {
            tracks.BeginFrame(frame);
            if (cha == null || root == null)
            {
                return;
            }

            tracks.Put("root", "matrix", Space.Matrix(root.localToWorldMatrix));
            tracks.Put("visible", "bool", cha.gameObject.activeInHierarchy && (oci.objectInfo == null || oci.objectInfo.visible) ? 1f : 0f);

            Matrix4x4 toRoot = root.worldToLocalMatrix;
            transformBuffer.Clear();
            root.GetComponentsInChildren(true, transformBuffer);
            foreach (var t in transformBuffer)
            {
                if (t == root)
                {
                    continue;
                }
                Space.Matrix(toRoot * t.localToWorldMatrix, matrix, 0);
                Channel ch;
                if (!boneChannels.TryGetValue(t, out ch))
                {
                    ch = tracks.Get("bone:" + paths.Name(t), "matrix", 12);
                    boneChannels[t] = ch;
                }
                ch.Put(frame, matrix);
            }

            rendererBuffer.Clear();
            root.GetComponentsInChildren(true, rendererBuffer);
            foreach (var r in rendererBuffer)
            {
                Channel vis;
                if (!visChannels.TryGetValue(r, out vis))
                {
                    string name = paths.Name(r.transform);
                    if (!renderers.Contains(name))
                    {
                        renderers.Add(name, Describe(r));
                    }
                    vis = tracks.Get("vis:" + name, "bool", 1);
                    visChannels[r] = vis;
                }
                vis.Put(frame, r.enabled && r.gameObject.activeInHierarchy ? 1f : 0f);
                Channel shadow;
                if (!shadowChannels.TryGetValue(r, out shadow))
                {
                    // Shadow casting (Renderer Editor): cast mode (0 off, 1 on, 2 two-sided, 3 shadows only) + 4 x receive.
                    shadow = tracks.Get("shadow:" + paths.Name(r.transform), "shadow_mode", 1);
                    shadowChannels[r] = shadow;
                }
                shadow.Put(frame, (float)(int)r.shadowCastingMode + (r.receiveShadows ? 4f : 0f));
                string path;
                if (!rendererPaths.TryGetValue(r, out path))
                {
                    path = paths.Name(r.transform);
                    rendererPaths[r] = path;
                }
                if (r.gameObject.activeInHierarchy)
                {
                    materials.Sample(tracks, frame, r, path);
                }

                var smr = r as SkinnedMeshRenderer;
                if (smr != null && smr.sharedMesh != null && smr.sharedMesh.blendShapeCount > 0)
                {
                    int n = smr.sharedMesh.blendShapeCount;
                    var weights = new float[n];
                    for (int i = 0; i < n; i++)
                    {
                        weights[i] = smr.GetBlendShapeWeight(i);
                    }
                    int existing;
                    if (tracks.WidthOf("shape:" + path, out existing) && existing != n)
                    {
                        // A different mesh now sits at this path (an outfit swap); give it its own channel.
                        tracks.Put("shape:" + path + "@" + n, "weights", weights);
                    }
                    else
                    {
                        tracks.Put("shape:" + path, "weights", weights);
                    }
                }
            }

            SampleCloth(frame);
            SampleFace();
            SampleEyeTextures();
            SampleStatus();
        }

        /// <summary>
        /// "cloth:&lt;path&gt;": Unity Cloth (simulated cloth, not bones) moves the mesh's vertices
        /// directly; their positions every frame, in the cloth renderer's local space (3 floats each).
        /// </summary>
        private void SampleCloth(int frame)
        {
            clothBuffer.Clear();
            root.GetComponentsInChildren(false, clothBuffer);
            ScanPhysics(frame);
            if (!RecordCloth)
            {
                return;
            }
            foreach (var cloth in clothBuffer)
            {
                if (!cloth.enabled)
                {
                    continue;
                }
                var v = cloth.vertices;
                if (v == null || v.Length == 0)
                {
                    continue;
                }
                var record = new float[v.Length * 3];
                for (int i = 0; i < v.Length; i++)
                {
                    record[i * 3] = v[i].x;
                    record[i * 3 + 1] = v[i].y;
                    record[i * 3 + 2] = v[i].z;
                }
                string name = "cloth:" + paths.Name(cloth.transform);
                int existing;
                if (tracks.WidthOf(name, out existing) && existing != record.Length)
                {
                    name += "@" + v.Length;
                }
                tracks.Get(name, "vertices", record.Length).Put(frame, record);
            }
        }

        /// <summary>
        /// Reads the settings of Unity Cloth and dynamic bone components (PhysicsCapture) the first time each
        /// is seen; looks again every second, since outfit and accessory changes create new ones.
        /// </summary>
        private void ScanPhysics(int frame)
        {
            if (lastPhysicsScan >= 0 && frame >= lastPhysicsScan && frame - lastPhysicsScan < 30)
            {
                return;
            }
            lastPhysicsScan = frame;
            Func<Transform, string> name = Name;
            foreach (var cloth in clothBuffer)
            {
                string key = "cloth:" + paths.Name(cloth.transform);
                if (!clothSettings.Contains(key))
                {
                    try
                    {
                        clothSettings.Set(key, PhysicsCapture.Cloth(cloth, name));
                    }
                    catch (Exception e)
                    {
                        Plugin.Log.LogWarning("Cloth settings of " + key + " couldn't be read: " + e.Message);
                        clothSettings.Set(key, null);
                    }
                }
            }
            var found = new JsonObject();
            try
            {
                PhysicsCapture.DynamicBones(root, name, found, "dynbone:");
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Dynamic bone settings couldn't be read: " + e.Message);
            }
            foreach (DictionaryEntry kv in found)
            {
                if (!dynamicBones.Contains(kv.Key))
                {
                    dynamicBones.Set((string)kv.Key, kv.Value);
                }
            }
        }

        /// <summary>A transform's bake name: its path below the character root, or "world:" and its full path outside.</summary>
        private string Name(Transform t)
        {
            for (var p = t; p != null; p = p.parent)
            {
                if (p == root)
                {
                    return paths.Name(t);
                }
            }
            return "world:" + Space.PathBelow(t, null);
        }

        private JsonObject NewEntries(JsonObject all)
        {
            var o = new JsonObject();
            foreach (DictionaryEntry kv in all)
            {
                if (settingsWritten.Add((string)kv.Key))
                {
                    o.Set((string)kv.Key, kv.Value);
                }
            }
            return o;
        }

        private JsonObject Describe(Renderer r)
        {
            var info = new JsonObject()
                .Set("name", r.name)
                .Set("owner", Owner(r.transform))
                .Set("type", r is SkinnedMeshRenderer ? "skinned" : (r is MeshRenderer ? "mesh" : r.GetType().Name));
            Mesh mesh = null;
            var smr = r as SkinnedMeshRenderer;
            if (smr != null)
            {
                mesh = smr.sharedMesh;
            }
            else
            {
                var mf = r.GetComponent<MeshFilter>();
                if (mf != null)
                {
                    mesh = mf.sharedMesh;
                }
            }
            if (mesh != null)
            {
                info.Set("mesh", mesh.name);
                if (mesh.blendShapeCount > 0)
                {
                    var names = new List<object>();
                    for (int i = 0; i < mesh.blendShapeCount; i++)
                    {
                        names.Add(mesh.GetBlendShapeName(i));
                    }
                    info.Set("blend_shapes", names);
                }
            }
            var mats = new List<object>();
            foreach (var m in r.sharedMaterials)
            {
                mats.Add(m != null ? m.name : null);
            }
            info.Set("materials", mats);
            return info;
        }

        /// <summary>What part of the character owns a transform: body, hair:N, clothes:N, accessory:N or other.</summary>
        private string Owner(Transform t)
        {
            for (var p = t; p != null && p != root; p = p.parent)
            {
                var go = p.gameObject;
                string found = Find(cha.objClothes, go, "clothes") ?? Find(cha.objAccessory, go, "accessory") ?? Find(cha.objHair, go, "hair");
                if (found != null)
                {
                    return found;
                }
                if (cha.objHead != null && go == cha.objHead)
                {
                    return "head";
                }
                if (cha.objBody != null && go == cha.objBody)
                {
                    return "body";
                }
            }
            return "other";
        }

        private static string Find(GameObject[] list, GameObject go, string kind)
        {
            if (list == null)
            {
                return null;
            }
            for (int i = 0; i < list.Length; i++)
            {
                if (list[i] != null && list[i] == go)
                {
                    return kind + ":" + i;
                }
            }
            return null;
        }

        private void SampleFace()
        {
            var fbs = cha.fbsCtrl;
            if (fbs == null)
            {
                return;
            }
            SampleController("eyes", fbs.EyesCtrl);
            SampleController("mouth", fbs.MouthCtrl);
            SampleController("eyebrow", fbs.EyebrowCtrl);
        }

        /// <summary>
        /// Reads, for every pattern of a face controller, the weights it set on its first target mesh:
        /// [open_0, closed_0, open_1, closed_1, …] in 0..1. A blend shape index shared by two patterns
        /// is read for both, so such patterns can't be told apart; the game's own lists don't share them.
        /// </summary>
        private void SampleController(string name, FBSBase ctrl)
        {
            if (ctrl == null || ctrl.FBSTarget == null || ctrl.FBSTarget.Length == 0)
            {
                return;
            }
            var target = ctrl.FBSTarget[0];
            var smr = target.GetSkinnedMeshRenderer();
            if (smr == null || target.PtnSet == null || smr.sharedMesh == null)
            {
                return;
            }
            int count = target.PtnSet.Length;
            int shapes = smr.sharedMesh.blendShapeCount;
            var record = new float[count * 2];
            for (int p = 0; p < count; p++)
            {
                var set = target.PtnSet[p];
                record[p * 2] = set.Open >= 0 && set.Open < shapes ? smr.GetBlendShapeWeight(set.Open) / 100f : 0f;
                record[p * 2 + 1] = set.Close >= 0 && set.Close < shapes ? smr.GetBlendShapeWeight(set.Close) / 100f : 0f;
            }
            if (!facePatterns.Contains(name))
            {
                facePatterns.Add(name, new JsonObject()
                    .Set("patterns", count)
                    .Set("mesh", paths.Name(smr.transform))
                    .Set("layout", "open,closed per pattern"));
            }
            tracks.Put("face:" + name, "patterns", record);
        }

        private void SampleEyeTextures()
        {
            var ctrls = cha.eyeLookMatCtrl;
            if (ctrls == null)
            {
                return;
            }
            for (int i = 0; i < ctrls.Length; i++)
            {
                var c = ctrls[i];
                if (c == null || c._renderer == null || c.texStates == null)
                {
                    continue;
                }
                var mat = c._renderer.sharedMaterial;
                if (mat == null)
                {
                    continue;
                }
                var record = new float[c.texStates.Length * 4];
                var names = new List<object>();
                for (int s = 0; s < c.texStates.Length; s++)
                {
                    var state = c.texStates[s];
                    names.Add(state.texName);
                    if (string.IsNullOrEmpty(state.texName) || !mat.HasProperty(state.texName))
                    {
                        record[s * 4 + 2] = 1f;
                        record[s * 4 + 3] = 1f;
                        continue;
                    }
                    Vector2 o = mat.GetTextureOffset(state.texName);
                    Vector2 sc = mat.GetTextureScale(state.texName);
                    record[s * 4] = o.x;
                    record[s * 4 + 1] = o.y;
                    record[s * 4 + 2] = sc.x;
                    record[s * 4 + 3] = sc.y;
                }
                string key = "eyetex:" + i;
                if (!eyeTextures.Contains(key))
                {
                    eyeTextures.Add(key, new JsonObject()
                        .Set("renderer", paths.Name(c._renderer.transform))
                        .Set("material", mat.name)
                        .Set("textures", names)
                        .Set("layout", "offset_x,offset_y,scale_x,scale_y per texture"));
                }
                tracks.Put(key, "uv", record);
            }
        }

        private void SampleStatus()
        {
            var s = cha.fileStatus;
            if (s == null)
            {
                return;
            }
            UsedCoordinates.Add(s.coordinateType);
            tracks.Put("status", "status", new[]
            {
                (float)s.coordinateType, s.hohoAkaRate, (float)s.tearsLv, s.skinTuyaRate, s.nipStandRate,
                s.eyesOpenMax, s.mouthOpenMax, (float)s.eyesPtn, (float)s.mouthPtn, (float)s.eyebrowPtn,
                (float)s.eyesLookPtn, (float)s.neckLookPtn,
            });
            if (s.clothesState != null)
            {
                var c = new float[s.clothesState.Length];
                for (int i = 0; i < c.Length; i++)
                {
                    c[i] = s.clothesState[i];
                }
                tracks.Put("clothes", "states", c);
            }
            if (s.showAccessory != null)
            {
                var a = new float[s.showAccessory.Length];
                for (int i = 0; i < a.Length; i++)
                {
                    a[i] = s.showAccessory[i] ? 1f : 0f;
                }
                tracks.Put("acc_show", "bools", a);
            }
        }

        /// <summary>
        /// The game's eye sets: an eye set (what Studio's eye menu picks, fileStatus.eyesPtn) is one eye
        /// shape pattern of the eye controller plus which gag-eye object shows. KKBP names its eye
        /// expression keys after these, so the add-on matches them by name.
        /// </summary>
        private List<object> Eyesets()
        {
            var list = new List<object>();
            if (cha.lstCtrl == null)
            {
                return list;
            }
            var infos = cha.lstCtrl.GetCategoryInfo(ChaListDefine.CategoryNo.cha_eyeset);
            if (infos == null)
            {
                return list;
            }
            var keys = new List<int>(infos.Keys);
            keys.Sort();
            foreach (int k in keys)
            {
                var info = infos[k];
                list.Add(new JsonObject()
                    .Set("id", k)
                    .Set("name", info.Name)
                    .Set("pattern", info.GetInfoInt(ChaListDefine.KeyType.EyesPtn))
                    .Set("gag", info.GetInfoInt(ChaListDefine.KeyType.EyeObjNo)));
            }
            return list;
        }

        /// <summary>A resumed bake: the header of this character's segments already written.</summary>
        public void Restore(IDictionary<string, object> header)
        {
            if (header != null && header.ContainsKey("materials"))
            {
                materials.Restore(header["materials"] as IDictionary<string, object>);
            }
        }

        /// <summary>The track file header: what the channels mean, beyond their names.</summary>
        public JsonObject Header()
        {
            return new JsonObject()
                .Set("subject", "character")
                .Set("status_layout", new object[]
                {
                    "coordinate", "blush", "tears_level", "skin_gloss", "nipple_stand", "eyes_open_max", "mouth_open_max",
                    "eyeset", "mouth_pattern", "eyebrow_pattern", "eye_look", "neck_look",
                })
                .Set("eyesets", Eyesets())
                .Set("renderers", renderers)
                .Set("face", facePatterns)
                .Set("eye_textures", eyeTextures)
                .Set("materials", materials.Header())
                .Set("cloth", NewEntries(clothSettings))
                .Set("dynamic_bones", NewEntries(dynamicBones));
        }
    }
}
