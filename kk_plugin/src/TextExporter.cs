using System;
using System.Collections.Generic;
using System.IO;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// Text Plugin (jim60105's KK_StudioTextPlugin) subtitles: a Studio folder named "-Text Plugin:..." with
    /// a child "TextObj" holding a Unity TextMesh. A TextMesh's geometry isn't reachable from scripts, so
    /// each text is drawn once, by itself, with the game's own font and shader, into a picture of its
    /// coverage (white, straight alpha): texts/text_NNN.png, with the rectangle it covers in the TextObj's
    /// space and that space relative to the folder. The add-on puts the picture on a plane there, in the
    /// text's colour. Visibility and colour per frame are sampled by SceneSampler ("folder:key:text").
    ///
    /// The game's fonts are dynamic: a glyph is in the font's texture only while some text has asked for
    /// it, and asking for new glyphs can rebuild the texture, which leaves meshes built before it pointing
    /// at the wrong places. Subtitles are set at a huge font size (500 in the PA-15 scene) and a tiny
    /// character size, so one text's glyphs alone nearly fill the largest texture the font can have; asked
    /// for at that size they don't fit and come out missing or as other glyphs (0.1.11 and 0.1.12, which
    /// asked for every text's glyphs at once and made it worse). The picture only needs
    /// <see cref="PixelsPerLine"/> pixels a line, so each text is drawn at that font size, with its
    /// character size raised to match (the geometry is the same), asks for its own glyphs only, and is
    /// drawn again whenever the texture was rebuilt while it was being drawn.
    /// </summary>
    internal static class TextExporter
    {
        public const string Prefix = "-Text Plugin:";
        private const int Layer = 31;
        private const int PixelsPerLine = 128;
        private const int MaxSide = 8192;
        /// <summary>The font size a text is drawn at (one glyph texel per output pixel), at most.</summary>
        internal const int DrawFontSize = PixelsPerLine;

        private static int rebuilds;

        private static void OnRebuilt(Font font)
        {
            rebuilds++;
        }

        private static void Request(TextMesh text)
        {
            if (text != null && text.font != null && text.font.dynamic && !string.IsNullOrEmpty(text.text))
            {
                text.font.RequestCharactersInTexture(text.text, text.fontSize, text.fontStyle);
            }
        }

        /// <summary>Asks for the text's glyphs and has the TextMesh build its mesh again from the font texture as it is now.</summary>
        private static void Refresh(TextMesh text)
        {
            Request(text);
            string s = text.text;
            text.text = "";
            text.text = s;
        }

        /// <summary>The size a TextMesh's font size stands for (0: the font's own).</summary>
        private static int EffectiveSize(Font font, int fontSize)
        {
            return fontSize > 0 ? fontSize : (font != null && font.fontSize > 0 ? font.fontSize : 16);
        }

        /// <summary>The font size to draw a dynamic font's text at: its own, capped at <see cref="DrawFontSize"/>.</summary>
        private static int DrawSize(Font font, int fontSize)
        {
            if (font == null || !font.dynamic)
            {
                return fontSize;
            }
            int effective = EffectiveSize(font, fontSize);
            return effective > DrawFontSize ? DrawFontSize : fontSize;
        }

        public static TextMesh Find(OCIFolder folder)
        {
            if (folder == null || folder.objectItem == null || folder.name == null || !folder.name.StartsWith(Prefix))
            {
                return null;
            }
            return folder.objectItem.GetComponentInChildren<TextMesh>(true);
        }

        /// <summary>What <see cref="SceneSampler"/> records per frame: shown (1/0) and the colour drawn (r, g, b, a).</summary>
        public static void Sample(TextMesh text, float[] into)
        {
            var renderer = text.GetComponent<MeshRenderer>();
            bool shown = text.gameObject.activeInHierarchy && renderer != null && renderer.enabled;
            var c = Colour(text, renderer);
            into[0] = shown ? 1f : 0f;
            into[1] = c.r;
            into[2] = c.g;
            into[3] = c.b;
            into[4] = c.a;
        }

        /// <summary>The colour the 3D text shader draws: the TextMesh's vertex colour times the material's.</summary>
        private static Color Colour(TextMesh text, Renderer renderer)
        {
            var m = renderer != null ? renderer.sharedMaterial : null;
            var mc = m != null && m.HasProperty("_Color") ? m.color : Color.white;
            return text.color * mc;
        }

        /// <summary>Describes the folder's text and writes its picture; null when the folder has no text.</summary>
        public static JsonObject Export(OCIFolder folder, string root, int index, List<string> notes)
        {
            var text = Find(folder);
            if (text == null)
            {
                return null;
            }
            var renderer = text.GetComponent<MeshRenderer>();
            var entry = new JsonObject()
                .Set("string", text.text)
                .Set("font", text.font != null ? text.font.name : null)
                .Set("font_size", text.fontSize)
                .Set("character_size", text.characterSize)
                .Set("line_spacing", text.lineSpacing)
                .Set("style", text.fontStyle.ToString())
                .Set("anchor", text.anchor.ToString())
                .Set("alignment", text.alignment.ToString())
                .Set("color", Space.Color(Colour(text, renderer)))
                .Set("local", Space.Matrix(folder.objectItem.transform.worldToLocalMatrix * text.transform.localToWorldMatrix));
            if (renderer == null || string.IsNullOrEmpty(text.text))
            {
                return entry.Set("file", null);
            }
            try
            {
                float[] rect;
                var png = Bake(text, renderer, out rect);
                if (png != null)
                {
                    string file = "texts/text_" + index.ToString("000") + ".png";
                    Directory.CreateDirectory(Path.Combine(root, "texts"));
                    File.WriteAllBytes(Path.Combine(root, file), png);
                    entry.Set("file", file).Set("rect", rect);
                }
                else
                {
                    entry.Set("file", null);
                }
            }
            catch (Exception e)
            {
                notes.Add("text \"" + Short(text.text) + "\" couldn't be drawn (" + e.Message + "); the add-on writes it with a Blender font");
                entry.Set("file", null);
            }
            return entry;
        }

        private static string Short(string s)
        {
            s = (s ?? "").Replace("\n", " ");
            return s.Length > 24 ? s.Substring(0, 24) + "..." : s;
        }

        /// <summary>
        /// Draws the text alone, unrotated and unscaled, with an orthographic camera facing its front, in
        /// white over black: the picture's red is the shader's coverage. The TextObj is moved out of the
        /// scene for the render and put back exactly as it was. <paramref name="rect"/> is the drawn
        /// rectangle (x min, y min, x max, y max) in the TextObj's space.
        /// </summary>
        private static byte[] Bake(TextMesh text, MeshRenderer renderer, out float[] rect)
        {
            rect = null;
            var t = text.transform;
            var go = text.gameObject;
            var parent = t.parent;
            var lp = t.localPosition;
            var lr = t.localRotation;
            var ls = t.localScale;
            int layer = go.layer;
            bool active = go.activeSelf;
            bool enabled = renderer.enabled;
            var mat = renderer.sharedMaterial;
            var matColour = mat != null && mat.HasProperty("_Color") ? mat.color : Color.white;
            var vertexColour = text.color;
            int fontSize = text.fontSize;
            float characterSize = text.characterSize;
            GameObject camObject = null;
            RenderTexture rt = null;
            Texture2D read = null;
            var previous = RenderTexture.active;
            Font.textureRebuilt += OnRebuilt;
            try
            {
                var far = new Vector3(0f, -10000f, 0f);
                t.SetParent(null, false);
                t.position = far;
                t.rotation = Quaternion.identity;
                t.localScale = Vector3.one;
                go.layer = Layer;
                go.SetActive(true);
                renderer.enabled = true;
                text.color = Color.white;
                if (mat != null && mat.HasProperty("_Color"))
                {
                    mat.color = Color.white;
                }
                int drawn = DrawSize(text.font, fontSize);
                if (drawn != fontSize)
                {
                    text.characterSize = characterSize * EffectiveSize(text.font, fontSize) / drawn;
                    text.fontSize = drawn;
                }
                Refresh(text);
                var b = renderer.bounds;
                float w = b.size.x, h = b.size.y;
                if (w <= 0f || h <= 0f)
                {
                    return null;
                }
                // A margin of one pixel's worth all round, so the edge texels aren't cut.
                int lines = Math.Max(1, text.text.Split('\n').Length);
                float ppu = PixelsPerLine * lines / h;
                if (w * ppu > MaxSide)
                {
                    ppu = MaxSide / w;
                }
                if (h * ppu > MaxSide)
                {
                    ppu = MaxSide / h;
                }
                float pad = 2f / ppu;
                float x0 = b.min.x - far.x - pad, x1 = b.max.x - far.x + pad;
                float y0 = b.min.y - far.y - pad, y1 = b.max.y - far.y + pad;
                int pw = Mathf.Clamp(Mathf.CeilToInt((x1 - x0) * ppu), 1, MaxSide);
                int ph = Mathf.Clamp(Mathf.CeilToInt((y1 - y0) * ppu), 1, MaxSide);
                rect = new[] { x0, y0, x1, y1 };

                camObject = new GameObject("KK2Blender text camera");
                camObject.hideFlags = HideFlags.HideAndDontSave;
                var cam = camObject.AddComponent<Camera>();
                cam.enabled = false;
                cam.orthographic = true;
                cam.orthographicSize = (y1 - y0) * 0.5f;
                cam.aspect = (x1 - x0) / (y1 - y0);
                cam.nearClipPlane = 0.001f;
                cam.farClipPlane = 2f + b.size.z;
                cam.clearFlags = CameraClearFlags.SolidColor;
                cam.backgroundColor = new Color(0, 0, 0, 0);
                cam.cullingMask = 1 << Layer;
                cam.allowMSAA = false;
                cam.allowHDR = false;
                cam.renderingPath = RenderingPath.Forward;
                camObject.transform.position = far + new Vector3((x0 + x1) * 0.5f, (y0 + y1) * 0.5f, b.min.z - far.z - 1f);
                camObject.transform.rotation = Quaternion.identity;
                rt = RenderTexture.GetTemporary(pw, ph, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear);
                cam.targetTexture = rt;
                // Drawn again while the font texture was rebuilt in between (the mesh would point at
                // glyphs that moved); a few tries settle it, as every glyph has been asked for by then.
                for (int attempt = 0; attempt < 4; attempt++)
                {
                    Refresh(text);
                    int before = rebuilds;
                    cam.Render();
                    if (rebuilds == before)
                    {
                        break;
                    }
                }
                cam.targetTexture = null;
                RenderTexture.active = rt;
                read = new Texture2D(pw, ph, TextureFormat.RGBA32, false, true);
                read.ReadPixels(new Rect(0, 0, pw, ph), 0, 0, false);
                read.Apply(false);
                var px = read.GetPixels32();
                for (int i = 0; i < px.Length; i++)
                {
                    px[i] = new Color32(255, 255, 255, px[i].r);
                }
                read.SetPixels32(px);
                read.Apply(false);
                return read.EncodeToPNG();
            }
            finally
            {
                Font.textureRebuilt -= OnRebuilt;
                RenderTexture.active = previous;
                if (rt != null)
                {
                    RenderTexture.ReleaseTemporary(rt);
                }
                if (read != null)
                {
                    UnityEngine.Object.DestroyImmediate(read);
                }
                if (camObject != null)
                {
                    UnityEngine.Object.DestroyImmediate(camObject);
                }
                text.fontSize = fontSize;
                text.characterSize = characterSize;
                text.color = vertexColour;
                if (mat != null && mat.HasProperty("_Color"))
                {
                    mat.color = matColour;
                }
                renderer.enabled = enabled;
                go.layer = layer;
                t.SetParent(parent, false);
                t.localPosition = lp;
                t.localRotation = lr;
                t.localScale = ls;
                go.SetActive(active);
            }
        }
    }
}
