using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using KK2Blender.Format;
using Studio;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// One Export All, as a coroutine:
    /// 1. make the export folder and save each character's card;
    /// 2. describe the scene (scene.json, written last, once the bake is complete);
    /// 3. bake: hold frame 0 while physics settles, then play the Timeline with a fixed frame rate
    ///    (Time.captureFramerate) and sample every object at the end of each frame;
    /// 4. write the track files, and ask KKBP to export the character meshes.
    /// Everything it changes (frame rate, physics update rates, Timeline state) is put back.
    /// </summary>
    internal sealed class ExportJob
    {
        public const int FormatVersion = 2;

        private readonly Plugin plugin;
        private bool cancel;
        private int savedCaptureFramerate;
        private readonly List<KeyValuePair<DynamicBone, float>> savedRates = new List<KeyValuePair<DynamicBone, float>>();
        private readonly List<KeyValuePair<DynamicBone_Ver02, float>> savedRates2 = new List<KeyValuePair<DynamicBone_Ver02, float>>();

        public ExportJob(Plugin plugin)
        {
            this.plugin = plugin;
            Status = "Starting";
        }

        public string Status { get; private set; }
        public bool Finished { get; private set; }
        public string Folder { get; private set; }
        public bool KkbpPending { get; private set; }

        public void Cancel()
        {
            cancel = true;
        }

        public IEnumerator Run()
        {
            IEnumerator inner = null;
            try
            {
                inner = Steps();
            }
            catch (Exception e)
            {
                Fail(e);
            }
            while (inner != null)
            {
                object current;
                try
                {
                    if (!inner.MoveNext())
                    {
                        break;
                    }
                    current = inner.Current;
                }
                catch (Exception e)
                {
                    Fail(e);
                    break;
                }
                yield return current;
            }
            Restore();
            DropScratch();
            Finished = true;
        }

        private string scratchDir;
        private readonly List<TrackSet> spilling = new List<TrackSet>();

        private void DropScratch()
        {
            foreach (var t in spilling)
            {
                t.Dispose();
            }
            spilling.Clear();
            if (scratchDir != null && Directory.Exists(scratchDir))
            {
                try
                {
                    Directory.Delete(scratchDir, true);
                }
                catch (IOException)
                {
                }
            }
        }

        private void Fail(Exception e)
        {
            Plugin.Log.LogError("Export failed: " + e);
            Status = "Failed: " + e.Message;
        }

        // Below this much free space an export doesn't start at all.
        private const long MinFreeBytes = 1L << 30;

        private IEnumerator Steps()
        {
            var studio = Singleton<Studio.Studio>.Instance;
            if (studio == null)
            {
                throw new InvalidOperationException("Studio isn't loaded.");
            }
            var objects = studio.dicObjectCtrl.Values.ToList();
            var characters = objects.OfType<OCIChar>().Where(c => c.charInfo != null).OrderBy(c => c.objectInfo.dicKey).ToList();

            int fps = plugin.Fps.Value;
            bool useTimeline = TimelineLink.Available && TimelineLink.RealDuration > 0f;
            float duration = useTimeline ? TimelineLink.RealDuration : plugin.FallbackSeconds.Value;
            // Timeline wraps its time at its duration, so a clip that fills the whole Timeline ends
            // one frame early (its last frame would show frame 0 again).
            bool fillsTimeline = useTimeline && Mathf.Abs(TimelineLink.Duration - duration) < 0.5f / fps;
            int frames = Mathf.Max(1, Mathf.RoundToInt(duration * fps) + (fillsTimeline ? 0 : 1));
            int segmentFrames = Mathf.Max(1, plugin.SegmentSeconds.Value * fps);
            int segmentCount = Segments.Count(frames, segmentFrames);

            // An unfinished export of this scene, length and settings is continued (progress.json).
            var key = ResumeKey(studio, objects, characters, frames, duration, useTimeline, fps, segmentFrames);
            string keyHash = ExportProgress.Hash(key);
            ExportProgress progress = null;
            if (plugin.ResumeUnfinished.Value && useTimeline)
            {
                string found = ExportProgress.FindResumable(plugin.OutputRoot.Value, keyHash);
                if (found != null)
                {
                    try
                    {
                        progress = ExportProgress.Load(Path.Combine(found, ExportProgress.FileName));
                        Folder = found;
                    }
                    catch (Exception e)
                    {
                        Plugin.Log.LogWarning("Couldn't read the unfinished export in " + found + " (" + e.Message + "); starting a new one.");
                        progress = null;
                    }
                }
            }
            bool resuming = progress != null;
            if (!resuming)
            {
                string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss", CultureInfo.InvariantCulture);
                Folder = Path.Combine(plugin.OutputRoot.Value, "kk2b_" + stamp);
                progress = new ExportProgress();
                progress.KeyHash = keyHash;
                progress["key"] = key;
                progress["frames"] = frames;
                progress["segment_frames"] = segmentFrames;
                progress["started"] = DateTime.Now.ToString("s", CultureInfo.InvariantCulture);
            }
            string cardsDir = Path.Combine(Folder, "cards");
            string tracksDir = Path.Combine(Folder, "tracks");
            string progressPath = Path.Combine(Folder, ExportProgress.FileName);
            Directory.CreateDirectory(cardsDir);
            Directory.CreateDirectory(tracksDir);
            Plugin.Log.LogInfo((resuming ? "Continuing the unfinished export in " : "Exporting to ") + Folder);
            if (resuming)
            {
                Status = "Continuing the unfinished export " + Path.GetFileName(Folder);
            }

            long free = DiskSpace.Free(Folder);
            if (free >= 0 && free < MinFreeBytes)
            {
                throw new IOException("Only " + Segments.Size(free) + " free on the export drive; free up space (a long export with several characters can need many GB) and try again.");
            }
            progress.Save(progressPath);

            // 1. Cards.
            Status = "Saving character cards";
            var charEntries = new List<JsonObject>();
            var ids = new List<string>();
            for (int i = 0; i < characters.Count; i++)
            {
                var oci = characters[i];
                string id = "c" + i.ToString("00", CultureInfo.InvariantCulture);
                ids.Add(id);
                string card = Path.Combine(cardsDir, id + ".png");
                SaveCard(oci.charInfo, card);
                charEntries.Add(Describe(oci, id));
            }
            yield return null;

            // The export's self-check (diagnostics.json/txt): characters, and the scene's section.
            var diagnostics = new Format.Bundle.Diagnostics { Exporter = Plugin.Name + " " + Plugin.Version };

            // 1b. Props: each item's meshes and materials as a .glb (kept from the earlier run when resuming).
            var propFiles = new Dictionary<int, string>();
            if (plugin.ExportProps.Value && progress.Has("props"))
            {
                foreach (var kv in (Dictionary<string, object>)progress["props"])
                {
                    propFiles[int.Parse(kv.Key, CultureInfo.InvariantCulture)] = (string)kv.Value;
                }
                foreach (var n in (List<object>)progress["prop_notes"])
                {
                    diagnostics.Scene.Add((string)n);
                }
            }
            else if (plugin.ExportProps.Value)
            {
                string propsDir = Path.Combine(Folder, "props");
                Directory.CreateDirectory(propsDir);
                var exporter = new PropExporter();
                var items = objects.OfType<OCIItem>().Where(o => o.objectItem != null).ToList();
                for (int i = 0; i < items.Count; i++)
                {
                    Status = "Writing props " + (i + 1) + "/" + items.Count;
                    byte[] glb = null;
                    try
                    {
                        glb = exporter.Export(items[i]);
                    }
                    catch (Exception e)
                    {
                        exporter.Warnings.Add(items[i].objectItem.name + ": " + e.Message);
                    }
                    if (glb != null)
                    {
                        string name = "item_" + items[i].objectInfo.dicKey + ".glb";
                        File.WriteAllBytes(Path.Combine(propsDir, name), glb);
                        propFiles[items[i].objectInfo.dicKey] = "props/" + name;
                    }
                    if (i % 10 == 9)
                    {
                        yield return null;
                    }
                }
                foreach (var w in exporter.Warnings)
                {
                    Plugin.Log.LogWarning("Prop: " + w);
                }
                diagnostics.Scene.AddRange(exporter.ItemNotes);
                var saved = new JsonObject();
                foreach (var kv in propFiles)
                {
                    saved.Set(kv.Key.ToString(CultureInfo.InvariantCulture), kv.Value);
                }
                progress["props"] = saved;
                progress["prop_notes"] = exporter.ItemNotes.Select(x => (object)x).ToList();
                progress.Save(progressPath);
            }

            // 1c. The map, as the game shows it now (kept from the earlier run when resuming).
            List<object> mapParts = null;
            var mapGroups = new List<Transform>();
            if (plugin.ExportMap.Value && progress.Has("map_parts"))
            {
                var restored = MapExporter.Restore((List<object>)progress["map_parts"]);
                if (restored != null)
                {
                    mapParts = (List<object>)progress["map_parts"];
                    mapGroups = restored;
                }
            }
            if (plugin.ExportMap.Value && mapParts == null)
            {
                Status = "Writing the map";
                yield return null;
                var mapWarnings = new List<string>();
                mapParts = MapExporter.Export(Folder, mapWarnings, mapGroups);
                foreach (var w in mapWarnings)
                {
                    Plugin.Log.LogWarning("Map: " + w);
                }
                progress["map_parts"] = mapParts;
                progress.Save(progressPath);
            }

            // 1d. Text Plugin subtitles, each drawn once with the game's font (TextExporter).
            var textEntries = new Dictionary<int, JsonObject>();
            var textNotes = new List<string>();
            TextExporter.Prepare(objects.OfType<OCIFolder>().Select(TextExporter.Find).Where(t => t != null));
            foreach (var f in objects.OfType<OCIFolder>().OrderBy(o => o.objectInfo.dicKey))
            {
                if (TextExporter.Find(f) == null)
                {
                    continue;
                }
                if (textEntries.Count == 0)
                {
                    Status = "Drawing subtitles";
                    yield return null;
                }
                var entry = TextExporter.Export(f, Folder, textEntries.Count, textNotes);
                if (entry != null)
                {
                    textEntries[f.objectInfo.dicKey] = entry;
                }
            }
            foreach (var n in textNotes)
            {
                Plugin.Log.LogWarning(n);
            }

            // 2. Static description (completed after the bake).
            var scene = new JsonObject()
                .Set("format", "kk2blender-scene")
                .Set("version", FormatVersion)
                .Set("exporter", new JsonObject().Set("name", Plugin.Name).Set("version", Plugin.Version).Set("game", "KK"))
                .Set("created", DateTime.Now.ToString("s", CultureInfo.InvariantCulture))
                .Set("space", "unity: left-handed, +Y up, metres; matrices are 3x4 row-major")
                .Set("screen", new object[] { Screen.width, Screen.height })
                .Set("characters", charEntries.Cast<object>().ToList())
                .Set("items", objects.OfType<OCIItem>().Where(o => o.objectItem != null).OrderBy(o => o.objectInfo.dicKey).Select(o => (object)Describe(o, propFiles)).ToList())
                .Set("folders", objects.OfType<OCIFolder>().OrderBy(o => o.objectInfo.dicKey).Select(o => (object)Describe(o, textEntries)).ToList())
                .Set("studio_lights", objects.OfType<OCILight>().OrderBy(o => o.objectInfo.dicKey).Select(o => (object)Describe(o)).ToList())
                .Set("studio_cameras", objects.OfType<OCICamera>().OrderBy(o => o.objectInfo.dicKey).Select(o => (object)new JsonObject()
                    .Set("key", o.objectInfo.dicKey)
                    .Set("name", o.name)
                    .Set("parent", Parent(o))
                    .Set("track", "studiocam:" + o.objectInfo.dicKey)).ToList())
                .Set("saved_views", SavedViews(studio))
                .Set("map", DescribeMap(studio, mapParts))
                .Set("effects", DescribeEffects(studio.sceneInfo));

            // 3. Bake, in segments: each is written as soon as it is recorded, so only one segment
            // uses scratch space, and an export that stops can continue from the last whole one.
            var charSamplers = characters.Select(c => new CharacterSampler(c) { RecordCloth = plugin.RecordClothVertices.Value }).ToList();
            var sceneSampler = new SceneSampler(objects);
            sceneSampler.SetMapParts(mapGroups);
            sceneSampler.Folder = Folder;
            var effects = new EffectsCapture(Folder);
            var audio = new AudioCapture(Folder);
            sceneSampler.Effects = effects;
            sceneSampler.Audio = audio;
            var time = new TrackSet();
            var subjects = new List<string>(ids) { "scene", "time" };
            var trackSets = charSamplers.Select(c => c.Tracks).Concat(new[] { sceneSampler.Tracks, time }).ToList();
            foreach (var t in trackSets)
            {
                t.Encode = plugin.CompressTracks.Value;
            }
            scratchDir = Path.Combine(Folder, ".scratch");
            if (Directory.Exists(scratchDir))
            {
                // Left by an earlier run that stopped; its records are in no segment.
                try
                {
                    Directory.Delete(scratchDir, true);
                }
                catch (IOException e)
                {
                    Plugin.Log.LogWarning("Couldn't remove the old scratch folder: " + e.Message);
                }
            }
            foreach (var s in charSamplers)
            {
                s.Tracks.SpillTo(scratchDir);
            }
            sceneSampler.Tracks.SpillTo(scratchDir);
            spilling.AddRange(charSamplers.Select(c => c.Tracks));
            spilling.Add(sceneSampler.Tracks);

            int done = 0;
            float resumeTime = 0f;
            if (resuming)
            {
                var notes = new List<string>();
                done = Segments.Verify(tracksDir, subjects, frames, segmentFrames, progress.SegmentsDone, notes);
                foreach (var n in notes)
                {
                    Plugin.Log.LogWarning(n);
                }
                if (done > 0)
                {
                    Status = "Reading the finished segments";
                    yield return null;
                    for (int k = 0; k < subjects.Count; k++)
                    {
                        var headers = new List<Dictionary<string, object>>();
                        for (int i = 0; i < done; i++)
                        {
                            var r = TrackReader.ReadHeader(Path.Combine(tracksDir, Segments.FileName(subjects[k], i)));
                            foreach (var c in r.Channels)
                            {
                                trackSets[k].Know(c.Name, c.Width);
                            }
                            headers.Add(r.Header);
                        }
                        var merged = TrackReader.MergeHeaders(headers);
                        if (k < charSamplers.Count)
                        {
                            charSamplers[k].Restore(merged);
                        }
                        else if (subjects[k] == "scene")
                        {
                            sceneSampler.Restore(merged);
                        }
                    }
                    audio.Restore(progress["audio"] as Dictionary<string, object>);
                    effects.Restore(progress["effects"] as Dictionary<string, object>);
                    var coordinates = progress["coordinates"] as Dictionary<string, object>;
                    for (int i = 0; i < charSamplers.Count && coordinates != null; i++)
                    {
                        object list;
                        if (coordinates.TryGetValue(ids[i], out list) && list is List<object>)
                        {
                            foreach (var c in (List<object>)list)
                            {
                                charSamplers[i].UsedCoordinates.Add(Convert.ToInt32(c, CultureInfo.InvariantCulture));
                            }
                        }
                    }
                }
            }
            int resumeFrame = done * segmentFrames;
            int preRoll = Mathf.RoundToInt(plugin.PreRollSeconds.Value * fps);
            int playFrom = Segments.PreRollStart(resumeFrame, preRoll);
            if (resumeFrame > 0)
            {
                resumeTime = playFrom < resumeFrame
                    ? FrameTime(tracksDir, playFrom, segmentFrames, fps)
                    : FrameTime(tracksDir, resumeFrame - 1, segmentFrames, fps) + 1f / fps;
                Plugin.Log.LogInfo("Resuming at frame " + resumeFrame + "/" + frames + " (" + done + " of " + segmentCount + " segments kept), playing from frame " + playFrom + " (" + resumeTime.ToString("0.000", CultureInfo.InvariantCulture) + " s) to let physics catch up");
            }
            foreach (var t in trackSets)
            {
                t.StartAt(resumeFrame);
            }

            savedCaptureFramerate = Time.captureFramerate;
            touched = true;
            Time.captureFramerate = fps;
            PhysicsEveryFrame();

            if (useTimeline)
            {
                TimelineLink.Stop();
            }

            // Every segment was already written (the earlier run stopped after the bake): nothing to play.
            int settle = resumeFrame >= frames ? 0 : Mathf.RoundToInt(plugin.SettleSeconds.Value * fps);
            if (resumeFrame >= frames)
            {
                playFrom = frames;
            }
            for (int i = 0; i < settle; i++)
            {
                if (cancel)
                {
                    Status = "Cancelled";
                    yield break;
                }
                Status = "Letting physics settle " + (i + 1) + "/" + settle;
                if (useTimeline)
                {
                    // Keep animations that Timeline doesn't drive at their start, too.
                    TimelineLink.Seek(resumeTime);
                }
                yield return new WaitForEndOfFrame();
            }

            var started = DateTime.Now;
            long writtenBefore = SegmentBytes(tracksDir, subjects, done);
            for (int f = playFrom; f < frames; f++)
            {
                // Frame playFrom is the settled state at its time; the next frames follow Play.
                yield return new WaitForEndOfFrame();
                if (cancel)
                {
                    Status = "Cancelled";
                    yield break;
                }
                bool record = f >= resumeFrame;
                if (record)
                {
                    foreach (var s in charSamplers)
                    {
                        s.Sample(f);
                    }
                    sceneSampler.Sample(f);
                    time.BeginFrame(f);
                    time.Put("time", "seconds", useTimeline ? TimelineLink.PlaybackTime : (float)f / fps);
                }
                if (f == playFrom && useTimeline)
                {
                    TimelineLink.Play();
                }
                if (!record)
                {
                    Status = "Catching up physics before frame " + resumeFrame + ": " + (f - playFrom + 1) + "/" + (resumeFrame - playFrom);
                    continue;
                }
                var elapsed = DateTime.Now - started;
                int recorded = f - resumeFrame + 1;
                double left = elapsed.TotalSeconds / recorded * (frames - f - 1);
                Status = "Recording frame " + (f + 1) + "/" + frames + ", about " + Math.Ceiling(left) + " s left";

                if ((f + 1) % segmentFrames == 0 || f == frames - 1)
                {
                    int index = f / segmentFrames;
                    Status = "Writing segment " + (index + 1) + "/" + segmentCount;
                    for (int i = 0; i < charSamplers.Count; i++)
                    {
                        charSamplers[i].Tracks.SaveSegment(Path.Combine(tracksDir, Segments.FileName(ids[i], index)), charSamplers[i].Header(), index);
                    }
                    sceneSampler.Tracks.SaveSegment(Path.Combine(tracksDir, Segments.FileName("scene", index)), sceneSampler.Header(), index);
                    time.SaveSegment(Path.Combine(tracksDir, Segments.FileName("time", index)), new JsonObject().Set("subject", "time"), index);
                    progress.SegmentsDone = index + 1;
                    var coords = new JsonObject();
                    for (int i = 0; i < charSamplers.Count; i++)
                    {
                        coords.Set(ids[i], charSamplers[i].UsedCoordinates.OrderBy(x => x).Select(x => (object)x).ToList());
                    }
                    progress["coordinates"] = coords;
                    progress["audio"] = audio.SaveState();
                    progress["effects"] = effects.SaveState();
                    progress.Save(progressPath);

                    // Will the rest fit? Judged from what the segments so far took.
                    int left2 = segmentCount - index - 1;
                    if (left2 > 0)
                    {
                        long written = SegmentBytes(tracksDir, subjects, index + 1);
                        long needed = Segments.EstimateRemaining(written - writtenBefore, index + 1 - done, left2);
                        free = DiskSpace.Free(Folder);
                        if (free >= 0 && needed > free)
                        {
                            Restore();
                            if (useTimeline)
                            {
                                TimelineLink.Stop();
                            }
                            throw new IOException("Not enough disk space: the rest of the bake needs about " + Segments.Size(needed) +
                                ", " + Segments.Size(free) + " is free. " + (index + 1) + " of " + segmentCount +
                                " segments are saved; free up space and press Export All again to continue from " +
                                ((index + 1) * segmentFrames / (float)fps).ToString("0", CultureInfo.InvariantCulture) + " s" +
                                (plugin.RecordClothVertices.Value ? " (turning off \"Record Unity cloth vertices\" makes it much smaller, but starts over)." : "."));
                        }
                    }
                }
            }
            if (useTimeline)
            {
                TimelineLink.Stop();
            }
            Restore();
            DropScratch();

            // 4. Files.
            Status = "Writing the scene description";
            yield return null;
            var segmentList = new Func<string, List<object>>(subject =>
                Enumerable.Range(0, segmentCount).Select(i => (object)("tracks/" + Segments.FileName(subject, i))).ToList());
            for (int i = 0; i < charEntries.Count; i++)
            {
                charEntries[i].Set("tracks", segmentList(ids[i]));
            }
            scene.Set("bake", new JsonObject()
                .Set("fps", fps)
                .Set("frame_count", frames)
                .Set("duration", duration)
                .Set("source", useTimeline ? "timeline" : "fixed_length")
                .Set("settle_seconds", plugin.SettleSeconds.Value)
                .Set("segments", new JsonObject().Set("frames", segmentFrames).Set("count", segmentCount)
                    .Set("resumed_at_frame", resumeFrame > 0 ? (object)resumeFrame : null)
                    .Set("pre_roll_frames", resumeFrame > 0 ? (object)(resumeFrame - playFrom) : null))
                .Set("cloth_vertices", plugin.RecordClothVertices.Value)
                .Set("tracks", new JsonObject().Set("scene", segmentList("scene")).Set("time", segmentList("time"))));

            if (plugin.ExportCharacterMeshes.Value && characters.Count > 0)
            {
                // Character meshes as KKBP Export Bundles, written here in Studio (Character/).
                var meshExport = new Character.CharacterMeshExport(Folder, characters, charSamplers.Select(c => c.Paths).ToList(), s => Status = s);
                meshExport.Diagnostics = diagnostics;
                if (!plugin.ExportAllOutfits.Value)
                {
                    meshExport.Outfits = charSamplers.Select(c => (ICollection<int>)c.UsedCoordinates).ToList();
                }
                foreach (var step in meshExport.Run())
                {
                    yield return step;
                }
                var failed = meshExport.Result.Contains("failures") ? (List<object>)meshExport.Result["failures"] : null;
                // Fallback when no character could be captured: ask KKBP's maker exporter instead.
                scene.Set("kkbp", failed != null && failed.Count == characters.Count ? RequestKkbp(cardsDir) : meshExport.Result);
            }
            scene.Set("look", effects.Describe());
            scene.Set("audio", audio.Describe());
            diagnostics.Scene.AddRange(effects.Notes);
            diagnostics.Scene.AddRange(audio.Notes);
            diagnostics.Scene.AddRange(Format.Bundle.SceneChecks.Audio(audio.Describe()));
            diagnostics.Scene.AddRange(textNotes);
            diagnostics.Scene.AddRange(SceneNotes(studio.sceneInfo));
            if (resumeFrame > 0)
            {
                diagnostics.Scene.Add("this export was continued from frame " + resumeFrame + " after an earlier run stopped; physics was played " +
                    (resumeFrame - playFrom) + " frames before it to catch up (Studio animations that Timeline doesn't drive restart there)");
            }
            scene.Set("warnings", diagnostics.Scene.Select(x => (object)x).ToList());
            Character.CharacterMeshExport.WriteDiagnostics(Folder, diagnostics);
            scene.Set("complete", true);
            File.WriteAllText(Path.Combine(Folder, "scene.json"), JsonWriter.Write(scene));
            progress.Complete = true;
            progress.Save(progressPath);

            Status = "Done: " + characters.Count + " character(s), " + frames + " frames" +
                (resumeFrame > 0 ? " (continued from frame " + resumeFrame + ")" : "") +
                (KkbpPending ? ". Start the main game once to export the character meshes." : ".");
            Plugin.Log.LogInfo(Status);
        }

        /// <summary>The Timeline time the earlier run recorded for a frame (its time track), else frame / fps.</summary>
        private static float FrameTime(string tracksDir, int frame, int segmentFrames, int fps)
        {
            try
            {
                int index = frame / segmentFrames;
                var r = TrackReader.Read(Path.Combine(tracksDir, Segments.FileName("time", index)));
                var c = r.Find("time");
                int row = c != null ? frame - index * segmentFrames - c.Start : -1;
                if (c != null && row >= 0 && row < c.Count)
                {
                    var bits = r.Bits(c);
                    float t = BitConverter.ToSingle(BitConverter.GetBytes(bits[row]), 0);
                    if (!float.IsNaN(t))
                    {
                        return t;
                    }
                }
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Couldn't read the recorded time of frame " + frame + ": " + e.Message);
            }
            return (float)frame / fps;
        }

        private static long SegmentBytes(string tracksDir, IList<string> subjects, int segments)
        {
            long total = 0;
            for (int i = 0; i < segments; i++)
            {
                foreach (var s in subjects)
                {
                    var f = new FileInfo(Path.Combine(tracksDir, Segments.FileName(s, i)));
                    if (f.Exists)
                    {
                        total += f.Length;
                    }
                }
            }
            return total;
        }

        /// <summary>
        /// What makes two exports the same, for resuming: the scene (its file when Studio loaded one, and
        /// what is in it), the clip length and frame rate, and every setting that changes what is written.
        /// </summary>
        private JsonObject ResumeKey(Studio.Studio studio, List<ObjectCtrlInfo> objects, List<OCIChar> characters, int frames,
            float duration, bool useTimeline, int fps, int segmentFrames)
        {
            var si = studio.sceneInfo;
            return new JsonObject()
                .Set("exporter", Plugin.Version)
                .Set("scene_path", ScenePath.Current)
                .Set("characters", characters.Select(c => (object)(c.objectInfo.dicKey + ":" + c.charInfo.chaFile.parameter.fullname)).ToList())
                .Set("items", objects.OfType<OCIItem>().Where(o => o.itemInfo != null).OrderBy(o => o.objectInfo.dicKey)
                    .Select(o => (object)(o.objectInfo.dicKey + ":" + o.itemInfo.group + "/" + o.itemInfo.category + "/" + o.itemInfo.no)).ToList())
                .Set("objects", objects.Count)
                .Set("map", si != null ? si.map : -1)
                .Set("frames", frames)
                .Set("duration", duration.ToString("R", CultureInfo.InvariantCulture))
                .Set("timeline", useTimeline)
                .Set("fps", fps)
                .Set("settle", plugin.SettleSeconds.Value.ToString("R", CultureInfo.InvariantCulture))
                .Set("segment_frames", segmentFrames)
                .Set("props", plugin.ExportProps.Value)
                .Set("map_export", plugin.ExportMap.Value)
                .Set("meshes", plugin.ExportCharacterMeshes.Value)
                .Set("all_outfits", plugin.ExportAllOutfits.Value)
                .Set("cloth_vertices", plugin.RecordClothVertices.Value)
                .Set("compress", plugin.CompressTracks.Value);
        }

        private static void SaveCard(ChaControl cha, string path)
        {
            var file = cha.chaFile;
            byte[] png = file.pngData;
            if (png == null || png.Length == 0)
            {
                // Cards need a picture in front; a character made in Studio may have none.
                var tex = new Texture2D(252, 352, TextureFormat.RGB24, false);
                file.pngData = tex.EncodeToPNG();
                UnityEngine.Object.Destroy(tex);
            }
            try
            {
                using (var stream = File.Create(path))
                {
                    if (!file.SaveCharaFile(stream, true))
                    {
                        throw new IOException("The game refused to save the card " + path);
                    }
                }
            }
            finally
            {
                file.pngData = png;
            }
        }

        private static JsonObject Describe(OCIChar oci, string id)
        {
            var cha = oci.charInfo;
            return new JsonObject()
                .Set("id", id)
                .Set("key", oci.objectInfo.dicKey)
                .Set("name", cha.chaFile.parameter.fullname)
                .Set("sex", (int)cha.sex)
                .Set("parent", Parent(oci))
                .Set("card", "cards/" + id + ".png")
                .Set("tracks", "tracks/" + id + ".k2t")
                .Set("coordinates", cha.chaFile.coordinate != null ? cha.chaFile.coordinate.Length : 0)
                .Set("coordinate", cha.fileStatus.coordinateType);
        }

        private static JsonObject Describe(OCIItem item, Dictionary<int, string> propFiles)
        {
            var info = item.itemInfo;
            var o = new JsonObject()
                .Set("key", item.objectInfo.dicKey)
                .Set("name", item.treeNodeObject != null ? item.treeNodeObject.textName : item.objectItem.name)
                .Set("parent", Parent(item))
                .Set("track", "item:" + item.objectInfo.dicKey)
                .Set("group", info.group)
                .Set("category", info.category)
                .Set("no", info.no)
                .Set("alpha", info.alpha)
                .Set("colors", info.color != null ? info.color.Select(c => (object)Space.Color(c)).ToList() : new List<object>());
            string model;
            if (propFiles.TryGetValue(item.objectInfo.dicKey, out model))
            {
                o.Set("model", model);
            }
            Info.ItemLoadInfo load;
            if (TryItemLoad(info.group, info.category, info.no, out load))
            {
                o.Set("asset", new JsonObject()
                    .Set("bundle", load.bundlePath)
                    .Set("file", load.fileName)
                    .Set("manifest", load.manifest)
                    .Set("name", load.name));
            }
            return o;
        }

        private static bool TryItemLoad(int group, int category, int no, out Info.ItemLoadInfo load)
        {
            load = null;
            var info = Singleton<Info>.Instance;
            Dictionary<int, Dictionary<int, Info.ItemLoadInfo>> byCategory;
            Dictionary<int, Info.ItemLoadInfo> byNo;
            return info != null
                && info.dicItemLoadInfo.TryGetValue(group, out byCategory)
                && byCategory.TryGetValue(category, out byNo)
                && byNo.TryGetValue(no, out load);
        }

        private static JsonObject Describe(OCIFolder folder, Dictionary<int, JsonObject> texts)
        {
            var d = new JsonObject()
                .Set("key", folder.objectInfo.dicKey)
                .Set("name", folder.name)
                .Set("parent", Parent(folder))
                .Set("track", "folder:" + folder.objectInfo.dicKey);
            JsonObject text;
            if (texts != null && texts.TryGetValue(folder.objectInfo.dicKey, out text))
            {
                d.Set("text", text);
            }
            return d;
        }

        private static JsonObject Describe(OCILight light)
        {
            var i = light.lightInfo;
            return new JsonObject()
                .Set("key", light.objectInfo.dicKey)
                .Set("parent", Parent(light))
                .Set("type", light.lightType.ToString().ToLowerInvariant())
                .Set("color", Space.Color(i.color))
                .Set("intensity", i.intensity)
                .Set("range", i.range)
                .Set("spot_angle", i.spotAngle)
                .Set("shadow", i.shadow)
                .Set("enable", i.enable);
        }

        private static object Parent(ObjectCtrlInfo o)
        {
            if (o.parentInfo == null || o.parentInfo.objectInfo == null)
            {
                return null;
            }
            return o.parentInfo.objectInfo.dicKey;
        }

        private static JsonObject DescribeMap(Studio.Studio studio, List<object> parts)
        {
            var si = studio.sceneInfo;
            if (si == null || si.map < 0)
            {
                return null;
            }
            var o = new JsonObject()
                .Set("no", si.map)
                .Set("option", si.mapOption)
                .Set("sun", si.sunLightType)
                .Set("position", Space.Vector(si.caMap.pos))
                .Set("rotation", Space.Vector(si.caMap.rot))
                .Set("track", "map")
                .Set("parts", parts ?? new List<object>());
            var info = Singleton<Info>.Instance;
            Info.MapLoadInfo load;
            if (info != null && info.dicMapLoadInfo.TryGetValue(si.map, out load))
            {
                o.Set("name", load.name);
                o.Set("bundle", load.bundlePath);
                o.Set("file", load.fileName);
            }
            return o;
        }

        /// <summary>
        /// Studio's saved camera views (the numbered camera buttons), placed the way CameraControl places
        /// its camera: rotation from the angles, position = rotation * distance + target. Matrix rows as
        /// in the tracks, plus the field of view and the target distance.
        /// </summary>
        private static List<object> SavedViews(Studio.Studio studio)
        {
            var list = new List<object>();
            var views = studio.sceneInfo != null ? studio.sceneInfo.cameraData : null;
            if (views == null)
            {
                return list;
            }
            for (int i = 0; i < views.Length; i++)
            {
                var v = views[i];
                if (v == null)
                {
                    continue;
                }
                var rot = Quaternion.Euler(v.rotate);
                var pos = rot * v.distance + v.pos;
                list.Add(new JsonObject()
                    .Set("index", i)
                    .Set("matrix", Space.Matrix(Matrix4x4.TRS(pos, rot, Vector3.one)))
                    .Set("fov", v.parse)
                    .Set("distance", Mathf.Abs(v.distance.z)));
            }
            return list;
        }

        /// <summary>Scene effects and installed plugins whose effect the export doesn't carry (SceneChecks).</summary>
        private static List<string> SceneNotes(SceneInfo si)
        {
            var notes = new List<string>();
            if (si != null)
            {
                var cam = Camera.main;
                var ace = cam != null ? cam.GetComponent<AmplifyColorEffect>() : null;
                bool tonemap = ace != null && ace.enabled && cam.allowHDR && ace.Tonemapper.ToString() != "Disabled";
                bool mask = ace != null && ace.enabled && (ace.MaskTexture != null || ace.UseDepthMask);
                notes.AddRange(Format.Bundle.SceneChecks.Effects(si.enableSunShafts, si.enableShadow, tonemap, mask,
                    QualitySettings.activeColorSpace == ColorSpace.Linear));
            }
            try
            {
                var ids = new List<string>();
                foreach (var kv in BepInEx.Bootstrap.Chainloader.PluginInfos)
                {
                    ids.Add(kv.Key);
                    if (kv.Value != null && kv.Value.Metadata != null)
                    {
                        ids.Add(kv.Value.Metadata.Name);
                    }
                }
                notes.AddRange(Format.Bundle.SceneChecks.Plugins(ids));
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("Couldn't list the installed plugins: " + e.Message);
            }
            return notes;
        }

        private static JsonObject DescribeEffects(SceneInfo si)
        {
            if (si == null)
            {
                return null;
            }
            return new JsonObject()
                .Set("ace", new JsonObject().Set("no", si.aceNo).Set("blend", si.aceBlend))
                .Set("ao", new JsonObject().Set("enable", si.enableAOE).Set("color", Space.Color(si.aoeColor)).Set("radius", si.aoeRadius))
                .Set("bloom", new JsonObject().Set("enable", si.enableBloom).Set("intensity", si.bloomIntensity).Set("blur", si.bloomBlur).Set("threshold", si.bloomThreshold))
                .Set("dof", new JsonObject().Set("enable", si.enableDepth).Set("focal_size", si.depthFocalSize).Set("aperture", si.depthAperture))
                .Set("vignette", new JsonObject().Set("enable", si.enableVignette))
                .Set("fog", new JsonObject().Set("enable", si.enableFog).Set("color", Space.Color(si.fogColor)).Set("height", si.fogHeight).Set("start", si.fogStartDistance))
                .Set("sun_shafts", new JsonObject().Set("enable", si.enableSunShafts).Set("color", Space.Color(si.sunColor)).Set("threshold", Space.Color(si.sunThresholdColor)))
                .Set("shadow", si.enableShadow)
                .Set("ambient_shadow", Space.Color(si.ambientShadow))
                .Set("ambient_shadow_strength", si.ambientShadowG)
                .Set("sun_caster", si.sunCaster)
                .Set("line_width", si.lineWidthG)
                .Set("line_color", si.lineColorG)
                .Set("ramp", si.rampG)
                .Set("ambient", Space.Color(RenderSettings.ambientLight))
                .Set("chara_light", new JsonObject()
                    .Set("color", Space.Color(si.charaLight.color))
                    .Set("intensity", si.charaLight.intensity)
                    .Set("rotation", new object[] { si.charaLight.rot[0], si.charaLight.rot[1] })
                    .Set("shadow", si.charaLight.shadow));
        }

        /// <summary>
        /// Writes KKBP's auto-export request (its ADR 0012): the next time the main game starts, the
        /// KKBP exporter loads every card in <paramref name="cardsDir"/> in the maker, exports each with
        /// all outfits into meshes/, writes its result and quits.
        /// </summary>
        private JsonObject RequestKkbp(string cardsDir)
        {
            string meshes = Path.Combine(Folder, "meshes");
            string request = Path.Combine(BepInEx.Paths.ConfigPath, "kkbp-autoexport.json");
            string result = Path.Combine(BepInEx.Paths.ConfigPath, "kkbp-autoexport.result.json");
            var info = new JsonObject()
                .Set("cards", "cards")
                .Set("output", "meshes")
                .Set("request", request)
                .Set("result", result);

            bool installed = Directory.GetFiles(BepInEx.Paths.PluginPath, "KKBP.Exporter.KK.dll", SearchOption.AllDirectories).Length > 0;
            info.Set("exporter_installed", installed);
            if (!installed)
            {
                Plugin.Log.LogWarning("The KKBP exporter isn't installed; character meshes weren't requested.");
                info.Set("state", "exporter_missing");
                return info;
            }
            if (File.Exists(request))
            {
                Plugin.Log.LogWarning("A KKBP auto-export request is already waiting (" + request + "); left it alone.");
                info.Set("state", "another_request_waiting");
                return info;
            }
            Directory.CreateDirectory(meshes);
            var body = new JsonObject()
                .Set("folder", cardsDir)
                .Set("output", meshes)
                .Set("options", new JsonObject().Set("all_outfits", true));
            File.WriteAllText(request, JsonWriter.Write(body));
            if (File.Exists(result))
            {
                File.Delete(result);
            }
            KkbpPending = true;
            info.Set("state", "requested");
            return info;
        }

        private void PhysicsEveryFrame()
        {
            // DynamicBone can update at its own rate; at a fixed capture rate that would skip or
            // repeat steps. -1 means once per frame (as VideoExport does).
            foreach (var b in Resources.FindObjectsOfTypeAll<DynamicBone>())
            {
                savedRates.Add(new KeyValuePair<DynamicBone, float>(b, b.m_UpdateRate));
                b.m_UpdateRate = -1f;
            }
            foreach (var b in Resources.FindObjectsOfTypeAll<DynamicBone_Ver02>())
            {
                savedRates2.Add(new KeyValuePair<DynamicBone_Ver02, float>(b, b.UpdateRate));
                b.UpdateRate = -1f;
            }
        }

        private bool restored;
        private bool touched;

        private void Restore()
        {
            if (restored || !touched)
            {
                return;
            }
            restored = true;
            Time.captureFramerate = savedCaptureFramerate;
            foreach (var kv in savedRates)
            {
                if (kv.Key != null)
                {
                    kv.Key.m_UpdateRate = kv.Value;
                }
            }
            foreach (var kv in savedRates2)
            {
                if (kv.Key != null)
                {
                    kv.Key.UpdateRate = kv.Value;
                }
            }
        }
    }
}
