using System;
using System.Collections.Generic;
using System.IO;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// Writes the loaded Studio map from the running game: one .glb per top-level part of the map,
    /// in the map root's space, with its baked lightmaps (Unity RGBM) on a second UV set. The map's
    /// own lights are in the bake (scene tracks, owner "map"). Hidden objects are written too (marked
    /// kk2b_active false), since the map's option toggle and time of day can show them during the clip.
    /// </summary>
    internal static class MapExporter
    {
        public static List<object> Export(string folder, List<string> warnings)
        {
            return Export(folder, warnings, null);
        }

        /// <summary>As above; <paramref name="exported"/> gets each written part's transform, in the order of
        /// the parts (SceneSampler records their renderers' visibility per frame).</summary>
        public static List<object> Export(string folder, List<string> warnings, List<Transform> exported)
        {
            var parts = new List<object>();
            var map = Singleton<Map>.Instance;
            if (map == null || map.mapRoot == null)
            {
                return parts;
            }
            string dir = Path.Combine(folder, "map");
            Directory.CreateDirectory(dir);
            var root = map.mapRoot.transform;
            var exporter = new PropExporter();
            // The map root's own renderers, then each child as its own file, so a big map isn't one huge file.
            var groups = new List<Transform>();
            // Every child, shown or not: the time of day and the map option switch objects on and off
            // during a clip ("map:<n>:vis" follows each renderer per frame; kk2b_active says how it was).
            foreach (Transform child in root)
            {
                groups.Add(child);
            }
            if (groups.Count == 0)
            {
                groups.Add(root);
            }
            for (int i = 0; i < groups.Count; i++)
            {
                byte[] glb;
                try
                {
                    glb = exporter.Export(groups[i], true, true);
                }
                catch (Exception e)
                {
                    warnings.Add("map part " + groups[i].name + ": " + e.Message);
                    continue;
                }
                if (glb == null)
                {
                    continue;
                }
                string name = "part_" + i.ToString("000") + ".glb";
                if (exported != null)
                {
                    exported.Add(groups[i]);
                }
                File.WriteAllBytes(Path.Combine(dir, name), glb);
                // The part's file is in the map root's space only when the group is the root; otherwise
                // it is in the child's space, placed by this matrix (relative to the map root).
                var m = root.worldToLocalMatrix * groups[i].localToWorldMatrix;
                parts.Add(new JsonObject()
                    .Set("name", groups[i].name)
                    .Set("file", "map/" + name)
                    .Set("matrix", Space.Matrix(m))
                    .Set("vis_track", "map:" + (parts.Count) + ":vis"));
            }
            warnings.AddRange(exporter.Warnings);
            return parts;
        }
    }
}
