using System;
using HarmonyLib;

namespace KK2Blender
{
    /// <summary>
    /// The scene file Studio last loaded, for matching an unfinished export to its scene when
    /// resuming. Studio keeps no path of its own, so Studio.LoadScene is watched. It can be stale (a
    /// scene cleared after loading), which is why the resume key also holds the scene's contents.
    /// </summary>
    internal static class ScenePath
    {
        public static string Current { get; private set; }

        public static void Install(string guid)
        {
            try
            {
                var harmony = new Harmony(guid);
                var load = AccessTools.Method(typeof(Studio.Studio), "LoadScene", new[] { typeof(string) });
                if (load != null)
                {
                    harmony.Patch(load, prefix: new HarmonyMethod(typeof(ScenePath), "OnLoad"));
                }
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Couldn't watch scene loads (resuming matches the scene by its contents only): " + e.Message);
            }
        }

        private static void OnLoad(string __0)
        {
            Current = __0;
        }
    }
}
