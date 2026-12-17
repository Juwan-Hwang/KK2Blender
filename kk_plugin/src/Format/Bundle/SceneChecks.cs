using System;
using System.Collections.Generic;
using System.Globalization;

namespace KK2Blender.Format.Bundle
{
    /// <summary>
    /// Scene-level self-check: what the game draws that the export doesn't carry, or carries only
    /// approximately, written to diagnostics (scene section) and scene.json ("warnings"). Unity-free: the
    /// exporter passes plain values.
    /// </summary>
    public static class SceneChecks
    {
        /// <summary>Studio's scene effects the Blender add-on doesn't reproduce exactly (exporter 0.1.8: the
        /// colour LUTs, ambient shadow, line width and sun shafts are exported and mirrored).</summary>
        public static List<string> Effects(int aceNo, float aceBlend, bool sunShafts, bool shadow, float[] ambientShadow)
        {
            return Effects(sunShafts, shadow, false, false, false);
        }

        /// <summary>As above, from what the camera's components are set to: Amplify Color's tonemapping (only
        /// with an HDR camera) and its masks, which the add-on's LUT grading leaves out.</summary>
        public static List<string> Effects(bool sunShafts, bool shadow, bool aceTonemapping, bool aceMask, bool linearColorSpace)
        {
            var w = new List<string>();
            if (sunShafts)
            {
                w.Add("sun shafts are approximated with Blender's Sun Beams glare (position, colour and strength per frame)");
            }
            if (!shadow)
            {
                w.Add("Studio's shadows are off; the Blender lights are set not to cast shadows");
            }
            if (aceTonemapping)
            {
                w.Add("Amplify Color's tonemapping (HDR camera) is not reproduced; its LUT grading is");
            }
            if (aceMask)
            {
                w.Add("Amplify Color's mask (texture or depth) is not reproduced; the LUT grades the whole picture");
            }
            return w;
        }

        /// <summary>Notes on the scene's sound (AudioCapture's description: "sources" with their mixer groups).</summary>
        public static List<string> Audio(JsonObject audio)
        {
            var w = new List<string>();
            var sources = audio != null && audio.Contains("sources") ? audio["sources"] as System.Collections.IDictionary : null;
            if (sources == null || sources.Count == 0)
            {
                return w;
            }
            foreach (System.Collections.DictionaryEntry kv in sources)
            {
                var src = kv.Value as System.Collections.IDictionary;
                if (src != null && src.Contains("mixer_group") && src["mixer_group"] != null)
                {
                    w.Add("the game's sound volume settings (its audio mixer groups) aren't applied; each sound plays at its own source's volume");
                    break;
                }
            }
            return w;
        }

        /// <summary>Installed plugins that change the picture at run time, and what the export does about them,
        /// keyed by a word of their BepInEx GUID or name (lower case, without spaces, dots or underscores).</summary>
        public static readonly KeyValuePair<string, string>[] KnownPlugins =
        {
            new KeyValuePair<string, string>("materialeditor",
                "Material Editor: material values are captured per frame for characters and items (colour, emission, light cancel, shadow colour, outline, texture offset and scale follow on items); texture swaps during the clip and properties the props' simple materials have no input for are baked as they were at export"),
            new KeyValuePair<string, string>("renderereditor",
                "Renderer Editor: renderer on/off and shadow casting are captured per frame for characters and items; turning shadow receiving off has no Blender equivalent and is not reproduced"),
            new KeyValuePair<string, string>("kkpe",
                "KKPE: captured, since the bake reads the final bone matrices at the end of each frame"),
            new KeyValuePair<string, string>("nodesconstraints",
                "NodesConstraints: captured, since the bake reads the final transforms at the end of each frame"),
            new KeyValuePair<string, string>("studioscenesettings",
                "Studio Scene Settings: the camera's clip planes are captured; Map Masking (a camera layer trick) is not reproduced"),
            new KeyValuePair<string, string>("postprocessingeffect",
                "PostProcessingEffect: its volumes are exported as they were at export; its colour grading is rebuilt as the post processing stack bakes it (exposure, contrast, saturation, filter, channel mixer, Neutral tonemapper), and bloom, vignette, depth of field, ambient occlusion, motion blur and chromatic aberration are mirrored; the rest is warned by the add-on"),
            new KeyValuePair<string, string>("studiotextplugin",
                "Text Plugin: each text is drawn with the game's font into texts/ and shown in Blender where and when the game shows it, in its colour; text edited during the clip keeps the words it had at export"),
            new KeyValuePair<string, string>("twolut",
                "TwoLut: its second LUT (Amplify Color's blend LUT) is exported with the first and mixed as in the game"),
        };

        public static string Normalize(string s)
        {
            if (string.IsNullOrEmpty(s))
            {
                return "";
            }
            var sb = new System.Text.StringBuilder(s.Length);
            foreach (char c in s.ToLowerInvariant())
            {
                if (c != ' ' && c != '.' && c != '_' && c != '-')
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        /// <summary>Notes for the installed plugins among <see cref="KnownPlugins"/>; ids are GUIDs and names.</summary>
        public static List<string> Plugins(IEnumerable<string> installedIds)
        {
            var ids = new List<string>();
            foreach (var g in installedIds)
            {
                ids.Add(Normalize(g));
            }
            var w = new List<string>();
            foreach (var kv in KnownPlugins)
            {
                if (ids.Exists(id => id.Contains(kv.Key)))
                {
                    w.Add(kv.Value);
                }
            }
            return w;
        }

        /// <summary>Per-item settings the export can't reproduce.</summary>
        public static List<string> Item(string name, bool materialEditorData, bool hasPatternTexture, bool patternBaked)
        {
            var w = new List<string>();
            if (hasPatternTexture && !patternBaked)
            {
                w.Add(name + ": its pattern couldn't be baked with the game's shader; the prop shows its plain colours");
            }
            if (materialEditorData)
            {
                w.Add(name + ": Material Editor edits are baked into the prop as they were at export, not per frame");
            }
            return w;
        }
    }
}
