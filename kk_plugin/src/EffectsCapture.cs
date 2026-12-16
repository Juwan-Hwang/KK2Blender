using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// The camera's look per frame, read from the components that draw it rather than from Studio's
    /// settings, so plugins that change them (TwoLut's second LUT, Studio Effect Settings, Timeline) are
    /// in the bake: channel "effects" of the scene tracks, laid out as <see cref="Layout"/>. Also writes
    /// what those values point at: the colour LUTs (luts/), the skybox as an equirectangular picture and
    /// the background images (background/), and a description of every camera component and of the
    /// Post Processing Stack v2 volumes (PostProcessingEffect) for scene.json.
    /// </summary>
    internal sealed class EffectsCapture
    {
        /// <summary>Column names of the "effects" channel (the scene track header repeats them).</summary>
        public static readonly string[] Layout =
        {
            "ace_lut", "ace_lut_blend", "ace_blend", "ace_exposure",
            "bloom_on", "bloom_intensity", "bloom_threshold", "bloom_blur",
            "vignette_on", "vignette_intensity", "vignette_blur", "vignette_chromatic",
            "dof_on", "dof_focal_size", "dof_aperture",
            "fog_on", "fog_r", "fog_g", "fog_b", "fog_start", "fog_height",
            "sun_shafts_on", "sun_r", "sun_g", "sun_b", "sun_threshold_r", "sun_threshold_g", "sun_threshold_b",
            "sun_x", "sun_y", "sun_z", "sun_intensity", "sun_blur_radius", "sun_max_radius",
            "shadow_on",
            "ambient_shadow_r", "ambient_shadow_g", "ambient_shadow_b", "ambient_shadow_a",
            "line_width", "line_color_a",
            "ambient_r", "ambient_g", "ambient_b",
            "map_sun", "map_option",
            "clear_flags", "bg_r", "bg_g", "bg_b", "bg_image", "skybox",
            "ao_on",
        };

        public static int Column(string name)
        {
            return Array.IndexOf(Layout, name);
        }

        private readonly string folder;
        private readonly Dictionary<int, int> lutOf = new Dictionary<int, int>();
        private readonly List<object> luts = new List<object>();
        private readonly Dictionary<int, int> skyOf = new Dictionary<int, int>();
        private readonly List<object> skies = new List<object>();
        private readonly Dictionary<string, int> imageOf = new Dictionary<string, int>();
        private readonly List<object> images = new List<object>();
        // Stable keys of the LUTs and skyboxes (index order), so a resumed bake numbers them the same.
        private readonly List<object> lutKeys = new List<object>();
        private readonly List<object> skyKeys = new List<object>();
        private readonly List<object> imageKeys = new List<object>();
        private readonly Dictionary<string, int> lutByKey = new Dictionary<string, int>();
        private readonly Dictionary<string, int> skyByKey = new Dictionary<string, int>();

        private static string LutKey(Texture tex)
        {
            return tex.name + "|" + tex.width + "x" + tex.height;
        }

        private static string SkyKey(Material sky)
        {
            return sky.name + "|" + (sky.shader != null ? sky.shader.name : "");
        }

        /// <summary>For progress.json: the LUTs, skyboxes and pictures written so far, with their keys.</summary>
        public JsonObject SaveState()
        {
            return new JsonObject()
                .Set("luts", luts).Set("lut_keys", lutKeys)
                .Set("skyboxes", skies).Set("sky_keys", skyKeys)
                .Set("background_images", images).Set("image_keys", imageKeys)
                .Set("notes", Notes);
        }

        public void Restore(IDictionary<string, object> state)
        {
            if (state == null)
            {
                return;
            }
            RestoreList(state, "luts", "lut_keys", luts, lutKeys, lutByKey);
            RestoreList(state, "skyboxes", "sky_keys", skies, skyKeys, skyByKey);
            RestoreList(state, "background_images", "image_keys", images, imageKeys, imageOf);
            var notes = state.ContainsKey("notes") ? state["notes"] as List<object> : null;
            if (notes != null)
            {
                foreach (var n in notes)
                {
                    Notes.Add(n as string);
                }
            }
        }

        private static void RestoreList(IDictionary<string, object> state, string listName, string keyName, List<object> list,
            List<object> keys, Dictionary<string, int> byKey)
        {
            var src = state.ContainsKey(listName) ? state[listName] as List<object> : null;
            var srcKeys = state.ContainsKey(keyName) ? state[keyName] as List<object> : null;
            if (src == null || srcKeys == null || src.Count != srcKeys.Count)
            {
                return;
            }
            for (int i = 0; i < src.Count; i++)
            {
                list.Add(src[i]);
                keys.Add(srcKeys[i]);
                var k = srcKeys[i] as string;
                if (k != null && !byKey.ContainsKey(k))
                {
                    byKey[k] = i;
                }
            }
        }
        public readonly List<string> Notes = new List<string>();

        public EffectsCapture(string folder)
        {
            this.folder = folder;
        }

        public float[] Sample()
        {
            var r = new float[Layout.Length];
            for (int i = 0; i < r.Length; i++)
            {
                r[i] = float.NaN;
            }
            var cam = Camera.main;
            var si = Singleton<Studio.Studio>.Instance != null ? Singleton<Studio.Studio>.Instance.sceneInfo : null;
            if (cam != null)
            {
                SampleAce(cam, r);
                SampleStandardEffects(cam, r);
                r[Column("clear_flags")] = (float)cam.clearFlags;
                r[Column("bg_r")] = cam.backgroundColor.r;
                r[Column("bg_g")] = cam.backgroundColor.g;
                r[Column("bg_b")] = cam.backgroundColor.b;
                r[Column("skybox")] = cam.clearFlags == CameraClearFlags.Skybox ? Skybox(RenderSettings.skybox) : -1f;
            }
            if (si != null)
            {
                r[Column("bloom_on")] = si.enableBloom ? 1f : 0f;
                r[Column("bloom_intensity")] = si.bloomIntensity;
                r[Column("bloom_threshold")] = si.bloomThreshold;
                r[Column("bloom_blur")] = si.bloomBlur;
                r[Column("vignette_on")] = si.enableVignette ? 1f : 0f;
                r[Column("dof_on")] = si.enableDepth ? 1f : 0f;
                r[Column("dof_focal_size")] = si.depthFocalSize;
                r[Column("dof_aperture")] = si.depthAperture;
                r[Column("fog_on")] = si.enableFog ? 1f : 0f;
                r[Column("fog_start")] = si.fogStartDistance;
                r[Column("fog_height")] = si.fogHeight;
                r[Column("shadow_on")] = si.enableShadow ? 1f : 0f;
                r[Column("map_sun")] = si.sunLightType;
                r[Column("map_option")] = si.mapOption ? 1f : 0f;
                r[Column("ao_on")] = si.enableAOE ? 1f : 0f;
            }
            var fog = RenderSettings.fogColor;
            r[Column("fog_r")] = fog.r;
            r[Column("fog_g")] = fog.g;
            r[Column("fog_b")] = fog.b;
            // The globals KK's toon shaders read: what SystemButtonCtrl sets from the scene (and what
            // any plugin changed since).
            var ambientShadow = Shader.GetGlobalColor("_ambientshadowG");
            r[Column("ambient_shadow_r")] = ambientShadow.r;
            r[Column("ambient_shadow_g")] = ambientShadow.g;
            r[Column("ambient_shadow_b")] = ambientShadow.b;
            r[Column("ambient_shadow_a")] = ambientShadow.a;
            r[Column("line_width")] = Shader.GetGlobalFloat("_linewidthG");
            r[Column("line_color_a")] = Shader.GetGlobalColor("_LineColorG").a;
            var amb = RenderSettings.ambientLight;
            r[Column("ambient_r")] = amb.r;
            r[Column("ambient_g")] = amb.g;
            r[Column("ambient_b")] = amb.b;
            r[Column("bg_image")] = BackgroundImage();
            return r;
        }

        // --- Amplify Color --------------------------------------------------------------------

        private void SampleAce(Camera cam, float[] r)
        {
            var ace = cam.GetComponent<AmplifyColorEffect>();
            if (ace == null || !ace.enabled)
            {
                r[Column("ace_lut")] = -1f;
                r[Column("ace_lut_blend")] = -1f;
                r[Column("ace_blend")] = 0f;
                return;
            }
            r[Column("ace_lut")] = Lut(ace.LutTexture);
            r[Column("ace_lut_blend")] = Lut(ace.LutBlendTexture);
            r[Column("ace_blend")] = Mathf.Clamp01(ace.BlendAmount);
            r[Column("ace_exposure")] = ace.Exposure;
        }

        /// <summary>Index of the LUT in luts (written on first sight), or -1 for none (identity).</summary>
        public int Lut(Texture tex)
        {
            if (tex == null || tex.width <= 0 || tex.height <= 0)
            {
                return -1;
            }
            int index;
            if (lutOf.TryGetValue(tex.GetInstanceID(), out index))
            {
                return index;
            }
            string key = LutKey(tex);
            if (lutByKey.TryGetValue(key, out index))
            {
                lutOf[tex.GetInstanceID()] = index;
                return index;
            }
            index = luts.Count;
            lutOf[tex.GetInstanceID()] = index;
            lutByKey[key] = index;
            lutKeys.Add(key);
            string file = "luts/lut_" + index.ToString("000") + ".png";
            try
            {
                Directory.CreateDirectory(Path.Combine(folder, "luts"));
                // Amplify's LUTs hold data, not colours: copied without colour conversion.
                var read = Character.TextureCapture.ReadBack(tex, tex.width, tex.height, true);
                File.WriteAllBytes(Path.Combine(folder, file), read.EncodeToPNG());
                UnityEngine.Object.DestroyImmediate(read);
                luts.Add(new JsonObject().Set("file", file).Set("name", tex.name).Set("width", tex.width).Set("height", tex.height));
            }
            catch (Exception e)
            {
                Notes.Add("colour LUT " + tex.name + " couldn't be read (" + e.Message + "); its grading is left out");
                luts.Add(new JsonObject().Set("file", null).Set("name", tex.name));
            }
            return index;
        }

        // --- Studio's other camera effects ------------------------------------------------------

        private static void SampleStandardEffects(Camera cam, float[] r)
        {
            var shafts = cam.GetComponent<UnityStandardAssets.ImageEffects.SunShafts>();
            if (shafts != null)
            {
                r[Column("sun_shafts_on")] = shafts.enabled ? 1f : 0f;
                r[Column("sun_r")] = shafts.sunColor.r;
                r[Column("sun_g")] = shafts.sunColor.g;
                r[Column("sun_b")] = shafts.sunColor.b;
                r[Column("sun_threshold_r")] = shafts.sunThreshold.r;
                r[Column("sun_threshold_g")] = shafts.sunThreshold.g;
                r[Column("sun_threshold_b")] = shafts.sunThreshold.b;
                // As SunShafts.OnRenderImage places the sun: its caster's viewport point, or the centre.
                var v = shafts.sunTransform != null ? cam.WorldToViewportPoint(shafts.sunTransform.position) : new Vector3(0.5f, 0.5f, 0f);
                r[Column("sun_x")] = v.x;
                r[Column("sun_y")] = v.y;
                r[Column("sun_z")] = v.z;
                r[Column("sun_intensity")] = shafts.sunShaftIntensity;
                r[Column("sun_blur_radius")] = shafts.sunShaftBlurRadius;
                r[Column("sun_max_radius")] = shafts.maxRadius;
            }
            else
            {
                r[Column("sun_shafts_on")] = 0f;
            }
            var vignette = cam.GetComponent<UnityStandardAssets.ImageEffects.VignetteAndChromaticAberration>();
            if (vignette != null)
            {
                r[Column("vignette_intensity")] = vignette.intensity;
                r[Column("vignette_blur")] = vignette.blur;
                r[Column("vignette_chromatic")] = vignette.chromaticAberration;
            }
        }

        // --- skybox and background images -------------------------------------------------------

        private const int SkyFace = 512;

        /// <summary>Index of the skybox in skyboxes (rendered on first sight), or -1.</summary>
        private float Skybox(Material sky)
        {
            if (sky == null)
            {
                return -1f;
            }
            int index;
            if (skyOf.TryGetValue(sky.GetInstanceID(), out index))
            {
                return index;
            }
            string key = SkyKey(sky);
            if (skyByKey.TryGetValue(key, out index))
            {
                skyOf[sky.GetInstanceID()] = index;
                return index;
            }
            index = skies.Count;
            skyOf[sky.GetInstanceID()] = index;
            skyByKey[key] = index;
            skyKeys.Add(key);
            string file = "background/sky_" + index.ToString("000") + ".png";
            try
            {
                Directory.CreateDirectory(Path.Combine(folder, "background"));
                File.WriteAllBytes(Path.Combine(folder, file), RenderSkybox());
                skies.Add(new JsonObject().Set("file", file).Set("material", sky.name)
                    .Set("shader", sky.shader != null ? sky.shader.name : "").Set("projection", "equirectangular_blender"));
            }
            catch (Exception e)
            {
                Notes.Add("the skybox " + sky.name + " couldn't be rendered (" + e.Message + ")");
                skies.Add(new JsonObject().Set("file", null).Set("material", sky.name));
            }
            return index;
        }

        private static readonly Vector3[] FaceDirections =
        {
            Vector3.forward, Vector3.back, Vector3.right, Vector3.left, Vector3.up, Vector3.down,
        };

        /// <summary>
        /// The skybox as an equirectangular PNG in Blender's mapping (world +X... as Blender's Environment
        /// Texture reads it): six 90° views of the sky alone (a camera that draws no layer), each pixel of
        /// the panorama taken from the view it falls in. Unity (x, y, z) is Blender (-x, -z, y).
        /// </summary>
        private static byte[] RenderSkybox()
        {
            var go = new GameObject("KK2Blender sky camera");
            var faces = new Color32[6][];
            var rotations = new Quaternion[6];
            try
            {
                var cam = go.AddComponent<Camera>();
                cam.enabled = false;
                cam.cullingMask = 0;
                cam.clearFlags = CameraClearFlags.Skybox;
                cam.fieldOfView = 90f;
                cam.aspect = 1f;
                cam.nearClipPlane = 0.1f;
                cam.farClipPlane = 10f;
                var rt = RenderTexture.GetTemporary(SkyFace, SkyFace, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Default);
                var read = new Texture2D(SkyFace, SkyFace, TextureFormat.RGBA32, false);
                var previous = RenderTexture.active;
                try
                {
                    cam.targetTexture = rt;
                    for (int i = 0; i < 6; i++)
                    {
                        var up = Mathf.Abs(FaceDirections[i].y) > 0.5f ? Vector3.forward : Vector3.up;
                        if (FaceDirections[i].y > 0.5f)
                        {
                            up = Vector3.back;
                        }
                        rotations[i] = Quaternion.LookRotation(FaceDirections[i], up);
                        go.transform.rotation = rotations[i];
                        cam.Render();
                        RenderTexture.active = rt;
                        read.ReadPixels(new Rect(0, 0, SkyFace, SkyFace), 0, 0, false);
                        read.Apply(false);
                        faces[i] = read.GetPixels32();
                    }
                }
                finally
                {
                    cam.targetTexture = null;
                    RenderTexture.active = previous;
                    RenderTexture.ReleaseTemporary(rt);
                    UnityEngine.Object.DestroyImmediate(read);
                }
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(go);
            }
            const int W = 2048, H = 1024;
            var pano = new Color32[W * H];
            var inverse = new Quaternion[6];
            for (int i = 0; i < 6; i++)
            {
                inverse[i] = Quaternion.Inverse(rotations[i]);
            }
            for (int y = 0; y < H; y++)
            {
                float lat = ((y + 0.5f) / H - 0.5f) * Mathf.PI;
                for (int x = 0; x < W; x++)
                {
                    float lon = ((x + 0.5f) / W - 0.5f) * 2f * Mathf.PI;
                    // Blender's equirectangular: u = atan2(dir.y, -dir.x) / 2pi + 0.5, v = lat / pi + 0.5.
                    float bx = -Mathf.Cos(lon) * Mathf.Cos(lat), by = Mathf.Sin(lon) * Mathf.Cos(lat), bz = Mathf.Sin(lat);
                    var dir = new Vector3(-bx, bz, -by);
                    int best = 0;
                    float bestDot = -2f;
                    for (int i = 0; i < 6; i++)
                    {
                        float d = Vector3.Dot(dir, FaceDirections[i]);
                        if (d > bestDot)
                        {
                            bestDot = d;
                            best = i;
                        }
                    }
                    var local = inverse[best] * dir;
                    float sx = local.x / local.z, sy = local.y / local.z;
                    int px = Mathf.Clamp((int)((sx + 1f) * 0.5f * SkyFace), 0, SkyFace - 1);
                    int py = Mathf.Clamp((int)((sy + 1f) * 0.5f * SkyFace), 0, SkyFace - 1);
                    pano[y * W + x] = faces[best][py * SkyFace + px];
                }
            }
            var tex = new Texture2D(W, H, TextureFormat.RGBA32, false);
            try
            {
                tex.SetPixels32(pano);
                tex.Apply(false);
                return tex.EncodeToPNG();
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(tex);
            }
        }

        private BackgroundCtrl studioBackground;
        private bool lookedForBackground;

        /// <summary>The background picture drawn behind the scene now: Studio's own (UserData/bg, a quad
        /// filling the screen) or the map's 2D background for its time of day. Index in background_images,
        /// or -1.</summary>
        private float BackgroundImage()
        {
            if (!lookedForBackground)
            {
                lookedForBackground = true;
                studioBackground = UnityEngine.Object.FindObjectOfType<BackgroundCtrl>();
            }
            var si = Singleton<Studio.Studio>.Instance != null ? Singleton<Studio.Studio>.Instance.sceneInfo : null;
            if (studioBackground != null && studioBackground.isVisible && si != null && !string.IsNullOrEmpty(si.background))
            {
                return Image("studio:" + si.background, () =>
                {
                    string path = UserData.Path + BackgroundList.dirName + "/" + si.background;
                    return File.Exists(path) ? File.ReadAllBytes(path) : null;
                }, si.background, "screen");
            }
            var map = Singleton<Map>.Instance;
            if (map != null && map.isSunLightInfo && map.sunLightInfo.bgParam != null)
            {
                var bg = map.sunLightInfo.bgParam;
                if (bg.visible && bg.image != null && bg.image.sprite != null && bg.image.sprite.texture != null)
                {
                    var tex = bg.image.sprite.texture;
                    return Image("map:" + tex.name + "|" + tex.width + "x" + tex.height, () =>
                    {
                        var read = Character.TextureCapture.ReadBack(tex, tex.width, tex.height, false);
                        try
                        {
                            return read.EncodeToPNG();
                        }
                        finally
                        {
                            UnityEngine.Object.DestroyImmediate(read);
                        }
                    }, tex.name, "screen");
                }
            }
            return -1f;
        }

        private float Image(string key, Func<byte[]> bytes, string name, string fit)
        {
            int index;
            if (imageOf.TryGetValue(key, out index))
            {
                return index;
            }
            index = images.Count;
            imageOf[key] = index;
            imageKeys.Add(key);
            string file = "background/image_" + index.ToString("000") + ".png";
            try
            {
                var data = bytes();
                if (data == null)
                {
                    throw new IOException("no picture");
                }
                Directory.CreateDirectory(Path.Combine(folder, "background"));
                File.WriteAllBytes(Path.Combine(folder, file), data);
                images.Add(new JsonObject().Set("file", file).Set("name", name).Set("fit", fit));
            }
            catch (Exception e)
            {
                Notes.Add("background picture " + name + " couldn't be written (" + e.Message + ")");
                images.Add(new JsonObject().Set("file", null).Set("name", name));
            }
            return index;
        }

        // --- description for scene.json ---------------------------------------------------------

        public JsonObject Describe()
        {
            var o = new JsonObject()
                .Set("layout", Layout)
                .Set("luts", luts)
                .Set("skyboxes", skies)
                .Set("background_images", images);
            var cam = Camera.main;
            if (cam != null)
            {
                var ace = cam.GetComponent<AmplifyColorEffect>();
                if (ace != null)
                {
                    o.Set("ace_component", new JsonObject()
                        .Set("tonemapper", ace.Tonemapper.ToString())
                        .Set("exposure", ace.Exposure)
                        .Set("quality", ace.QualityLevel.ToString())
                        .Set("hdr", cam.allowHDR)
                        .Set("linear", QualitySettings.activeColorSpace == ColorSpace.Linear)
                        .Set("mask", ace.MaskTexture != null || ace.UseDepthMask));
                }
                o.Set("camera_components", CameraComponents(cam));
                o.Set("post_processing", PostProcessingV2(cam));
            }
            return o;
        }

        /// <summary>Every behaviour on the render camera with its public plain fields: what each image
        /// effect is set to (plugins such as Studio Effect Settings write these directly).</summary>
        private static List<object> CameraComponents(Camera cam)
        {
            var list = new List<object>();
            foreach (var mb in cam.GetComponents<MonoBehaviour>())
            {
                if (mb == null)
                {
                    continue;
                }
                var fields = new JsonObject();
                foreach (var f in mb.GetType().GetFields(BindingFlags.Public | BindingFlags.Instance))
                {
                    object plain = Plain(SafeGet(f, mb));
                    if (plain != null)
                    {
                        fields.Set(f.Name, plain);
                    }
                }
                list.Add(new JsonObject().Set("type", mb.GetType().FullName).Set("enabled", mb.enabled).Set("fields", fields));
            }
            return list;
        }

        private static object SafeGet(FieldInfo f, object o)
        {
            try
            {
                return f.GetValue(o);
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static object Plain(object v)
        {
            if (v == null)
            {
                return null;
            }
            if (v is float || v is int || v is bool || v is string)
            {
                return v;
            }
            if (v is double)
            {
                return (float)(double)v;
            }
            if (v is Enum)
            {
                return v.ToString();
            }
            if (v is Color)
            {
                return Space.Color((Color)v);
            }
            if (v is Vector2)
            {
                var x = (Vector2)v;
                return new[] { x.x, x.y };
            }
            if (v is Vector3)
            {
                var x = (Vector3)v;
                return new[] { x.x, x.y, x.z };
            }
            if (v is Vector4)
            {
                var x = (Vector4)v;
                return new[] { x.x, x.y, x.z, x.w };
            }
            var obj = v as UnityEngine.Object;
            if (obj != null)
            {
                return "object:" + obj.name;
            }
            return null;
        }

        /// <summary>
        /// Post Processing Stack v2 (the PostProcessingEffect plugin ships it in its own assembly, so it
        /// is read by reflection): whether the camera has an enabled PostProcessLayer, and each active
        /// volume's effects with their parameters (overridden or not). LUT textures go to luts/.
        /// </summary>
        private JsonObject PostProcessingV2(Camera cam)
        {
            Type layerType = null, volumeType = null;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t;
                try
                {
                    t = asm.GetType("UnityEngine.Rendering.PostProcessing.PostProcessLayer");
                }
                catch (Exception)
                {
                    continue;
                }
                if (t != null)
                {
                    layerType = t;
                    volumeType = asm.GetType("UnityEngine.Rendering.PostProcessing.PostProcessVolume");
                    break;
                }
            }
            if (layerType == null)
            {
                return null;
            }
            var layer = cam.GetComponent(layerType) as Behaviour;
            var o = new JsonObject().Set("layer", layer != null && layer.enabled);
            var volumes = new List<object>();
            if (volumeType != null)
            {
                foreach (var vol in UnityEngine.Object.FindObjectsOfType(volumeType))
                {
                    var b = vol as Behaviour;
                    if (b == null || !b.isActiveAndEnabled)
                    {
                        continue;
                    }
                    var profile = Member(vol, "sharedProfile") ?? Member(vol, "profile");
                    var settings = new List<object>();
                    var list = profile != null ? Member(profile, "settings") as System.Collections.IEnumerable : null;
                    if (list != null)
                    {
                        foreach (var s in list)
                        {
                            if (s != null)
                            {
                                settings.Add(Effect(s));
                            }
                        }
                    }
                    volumes.Add(new JsonObject()
                        .Set("global", Member(vol, "isGlobal"))
                        .Set("weight", Member(vol, "weight"))
                        .Set("priority", Member(vol, "priority"))
                        .Set("effects", settings));
                }
            }
            o.Set("volumes", volumes);
            return o;
        }

        private JsonObject Effect(object setting)
        {
            var e = new JsonObject().Set("type", setting.GetType().Name);
            var p = new JsonObject();
            foreach (var f in setting.GetType().GetFields(BindingFlags.Public | BindingFlags.Instance))
            {
                var param = SafeGet(f, setting);
                if (param == null)
                {
                    continue;
                }
                var valueField = param.GetType().GetField("value", BindingFlags.Public | BindingFlags.Instance);
                if (valueField == null)
                {
                    object plain = Plain(param);
                    if (plain != null)
                    {
                        p.Set(f.Name, plain);
                    }
                    continue;
                }
                var value = SafeGet(valueField, param);
                var tex = value as Texture;
                object written = tex != null ? (object)new JsonObject().Set("lut", Lut(tex)).Set("name", tex.name) : Plain(value);
                var overridden = param.GetType().GetField("overrideState", BindingFlags.Public | BindingFlags.Instance);
                p.Set(f.Name, new JsonObject().Set("value", written).Set("override", overridden != null ? SafeGet(overridden, param) : null));
            }
            e.Set("params", p);
            return e;
        }

        private static object Member(object o, string name)
        {
            if (o == null)
            {
                return null;
            }
            var t = o.GetType();
            var prop = t.GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
            if (prop != null)
            {
                try
                {
                    return prop.GetValue(o, null);
                }
                catch (Exception)
                {
                    return null;
                }
            }
            var field = t.GetField(name, BindingFlags.Public | BindingFlags.Instance);
            return field != null ? SafeGet(field, o) : null;
        }
    }
}
