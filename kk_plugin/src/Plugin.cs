using System;
using System.IO;
using BepInEx;
using BepInEx.Configuration;
using BepInEx.Logging;
using KKAPI.Studio;
using KKAPI.Studio.UI;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// KK2Blender for CharaStudio: one "Export All" that writes the open scene (characters, their
    /// per-frame bones, faces and outfits, props, lights, camera and the map) to one folder for the
    /// Blender add-on. See docs/design.md and docs/bake-format.md.
    /// </summary>
    [BepInPlugin(Guid, Name, Version)]
    [BepInProcess("CharaStudio")]
    [BepInDependency(KKAPI.KoikatuAPI.GUID, KKAPI.KoikatuAPI.VersionConst)]
    public sealed class Plugin : BaseUnityPlugin
    {
        public const string Guid = "com.juwanhwang.kk2blender";
        public const string Name = "KK2Blender";
        public const string Version = "0.1.12";

        internal static ManualLogSource Log;
        internal static Plugin Instance;

        internal ConfigEntry<string> OutputRoot;
        internal ConfigEntry<int> Fps;
        internal ConfigEntry<float> SettleSeconds;
        internal ConfigEntry<float> FallbackSeconds;
        internal ConfigEntry<bool> ExportCharacterMeshes;
        internal ConfigEntry<bool> ExportAllOutfits;
        internal ConfigEntry<bool> ExportProps;
        internal ConfigEntry<bool> ExportMap;
        internal ConfigEntry<bool> RecordClothVertices;
        internal ConfigEntry<int> SegmentSeconds;
        internal ConfigEntry<bool> ResumeUnfinished;
        internal ConfigEntry<float> PreRollSeconds;
        internal ConfigEntry<bool> CompressTracks;
        internal ConfigEntry<KeyboardShortcut> WindowKey;

        private ExportJob job;
        private Window window;

        private void Awake()
        {
            Log = Logger;
            Instance = this;

            OutputRoot = Config.Bind("Export", "Output folder", Path.Combine(Paths.GameRootPath, Path.Combine("UserData", "kk2blender")),
                "Each export goes into a new subfolder here, named after the scene and the time.");
            Fps = Config.Bind("Export", "Frames per second", 30,
                new ConfigDescription("Frame rate of the bake. Physics is stepped at this rate, so use the rate you will render at.",
                    new AcceptableValueRange<int>(1, 120)));
            SettleSeconds = Config.Bind("Export", "Physics settle time", 2f,
                new ConfigDescription("Seconds the scene is held at frame 0 before recording, so hair and skirts come to rest.",
                    new AcceptableValueRange<float>(0f, 30f)));
            FallbackSeconds = Config.Bind("Export", "Length without Timeline", 10f,
                new ConfigDescription("How long to record when the scene has no Timeline animation (Studio poses and animations still play).",
                    new AcceptableValueRange<float>(0.1f, 600f)));
            ExportCharacterMeshes = Config.Bind("Export", "Prepare character meshes", true,
                "Write each character's meshes, textures and shape keys as a KKBP Export Bundle.");
            ExportAllOutfits = Config.Bind("Export", "Export all outfits", false,
                "Off: only the outfits the scene uses (the current one and any the animation switches to). On: every outfit on the card.");
            ExportProps = Config.Bind("Export", "Export props", true,
                "Write each Studio item's meshes and simple materials, so props come into Blender with their shape and colours.");
            ExportMap = Config.Bind("Export", "Export map", true,
                "Write the loaded map's meshes, materials and baked lightmaps.");
            RecordClothVertices = Config.Bind("Export", "Record Unity cloth vertices", true,
                "Record every vertex of Unity Cloth (simulated skirts and capes) each frame, so Blender plays the game's cloth exactly. " +
                "Off: much smaller exports; the cloth's settings are still exported, for the add-on's experimental Blender cloth simulation.");
            SegmentSeconds = Config.Bind("Long exports", "Segment length", 30,
                new ConfigDescription("The bake is written in pieces of this many seconds. Only the piece being recorded uses scratch space, " +
                    "and an export that stops (disk full, crash) can continue from the last finished piece.",
                    new AcceptableValueRange<int>(5, 600)));
            ResumeUnfinished = Config.Bind("Long exports", "Resume unfinished exports", true,
                "When an unfinished export of the same scene, length and settings is in the output folder, continue it instead of starting over " +
                "(needs Timeline: without it Studio's animations can't be started from the middle).");
            PreRollSeconds = Config.Bind("Long exports", "Resume pre-roll", 2f,
                new ConfigDescription("When resuming, the scene plays this many seconds before the first missing frame without recording, " +
                    "so hair, skirts and other physics are moving as they were.", new AcceptableValueRange<float>(0f, 30f)));
            CompressTracks = Config.Bind("Long exports", "Lossless track compression", true,
                "Store moving channels compactly (exact: the add-on restores every bit). Off: plain float32, larger files.");
            WindowKey = Config.Bind("General", "Window key", new KeyboardShortcut(KeyCode.E, KeyCode.LeftControl, KeyCode.LeftShift),
                "Shows or hides the KK2Blender window.");

            ScenePath.Install(Guid);
            window = new Window(this);
            StudioAPI.StudioLoadedChanged += (s, e) => AddToolbarButton();
        }

        private void AddToolbarButton()
        {
            try
            {
                CustomToolbarButtons.AddLeftToolbarButton(Icon.Make(), () => window.Visible = !window.Visible);
            }
            catch (Exception e)
            {
                Log.LogWarning("Couldn't add the toolbar button (use " + WindowKey.Value + "): " + e.Message);
            }
        }

        internal bool Busy
        {
            get { return job != null && !job.Finished; }
        }

        internal ExportJob Job
        {
            get { return job; }
        }

        internal void StartExport()
        {
            if (Busy)
            {
                return;
            }
            job = new ExportJob(this);
            StartCoroutine(job.Run());
        }

        internal void CancelExport()
        {
            if (Busy)
            {
                job.Cancel();
            }
        }

        private void Update()
        {
            if (WindowKey.Value.IsDown())
            {
                window.Visible = !window.Visible;
            }
        }

        private void OnGUI()
        {
            window.Draw();
        }
    }
}
