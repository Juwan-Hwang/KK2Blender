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
        /// <summary>Studio's scene effects the Blender add-on doesn't reproduce.</summary>
        public static List<string> Effects(int aceNo, float aceBlend, bool sunShafts, bool shadow, float[] ambientShadow)
        {
            var w = new List<string>();
            if (aceNo > 0 && aceBlend > 0f)
            {
                w.Add("colour grading (Amplify Color LUT " + aceNo.ToString(CultureInfo.InvariantCulture) + ", blend " +
                      aceBlend.ToString("0.00", CultureInfo.InvariantCulture) + ") is not exported");
            }
            if (sunShafts)
            {
                w.Add("sun shafts are not exported");
            }
            if (!shadow)
            {
                w.Add("Studio's shadows are off; the Blender lights are set not to cast shadows");
            }
            if (ambientShadow != null && ambientShadow.Length >= 3)
            {
                for (int i = 0; i < 3; i++)
                {
                    if (Math.Abs(ambientShadow[i] - 0.5019608f) > 0.02f)
                    {
                        w.Add("the ambient shadow colour tints KK's toon shadows; Blender keeps its own shadow tint");
                        break;
                    }
                }
            }
            return w;
        }

        /// <summary>Installed plugins that change the picture at run time, and what the export does about them,
        /// keyed by a word of their BepInEx GUID or name (lower case, without spaces, dots or underscores).</summary>
        public static readonly KeyValuePair<string, string>[] KnownPlugins =
        {
            new KeyValuePair<string, string>("materialeditor",
                "Material Editor: changes to characters' materials are captured per frame; on Studio items the renderer on/off and the item's Studio colours, emission, light cancel and alpha are, while other material edits on items are baked into the prop as they were at export"),
            new KeyValuePair<string, string>("renderereditor",
                "Renderer Editor: renderer on/off is captured per frame for characters and items; shadow casting and receiving changes are not exported"),
            new KeyValuePair<string, string>("kkpe",
                "KKPE: captured, since the bake reads the final bone matrices at the end of each frame"),
            new KeyValuePair<string, string>("nodesconstraints",
                "NodesConstraints: captured, since the bake reads the final transforms at the end of each frame"),
            new KeyValuePair<string, string>("studioscenesettings",
                "Studio Scene Settings: the camera's clip planes are captured; its skybox, fog and other settings are not exported"),
            new KeyValuePair<string, string>("postprocessingeffect",
                "PostProcessingEffect: its post effects (bloom, colour grading, AO) are not exported; Studio's own effects are mirrored"),
            new KeyValuePair<string, string>("twolut",
                "TwoLut: its colour LUTs are not exported"),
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
