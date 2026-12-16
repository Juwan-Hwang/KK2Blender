using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using KK2Blender.Format;
using Xunit;

namespace KK2Blender.Tests
{
    public class ResumeTests : IDisposable
    {
        private readonly string root = Path.Combine(Path.GetTempPath(), "k2b_resume_" + Guid.NewGuid().ToString("N"));

        public ResumeTests()
        {
            Directory.CreateDirectory(root);
        }

        public void Dispose()
        {
            Directory.Delete(root, true);
        }

        private static JsonObject Key(int frames)
        {
            return new JsonObject().Set("scene_path", "C:/scenes/a.png").Set("frames", frames).Set("fps", 30)
                .Set("items", new List<object> { "1:0/1/2", "3:4/5/6" }).Set("settle", "2");
        }

        [Fact]
        public void TheKeyHashIsStableAcrossSavingAndKeyOrder()
        {
            var a = Key(18750);
            var b = new JsonObject().Set("settle", "2").Set("fps", 30.0).Set("frames", 18750)
                .Set("items", new List<object> { "1:0/1/2", "3:4/5/6" }).Set("scene_path", "C:/scenes/a.png");
            Assert.Equal(ExportProgress.Hash(a), ExportProgress.Hash(b));
            Assert.NotEqual(ExportProgress.Hash(a), ExportProgress.Hash(Key(18749)));
            Assert.Matches("^[0-9a-f]{16}$", ExportProgress.Hash(a));

            // What progress.json holds reads back (as doubles and Dictionaries) to the same hash.
            var p = new ExportProgress { KeyHash = ExportProgress.Hash(a) };
            p["key"] = a;
            string path = Path.Combine(root, "progress.json");
            p.Save(path);
            var back = ExportProgress.Load(path);
            Assert.Equal(p.KeyHash, ExportProgress.Hash((Dictionary<string, object>)back["key"]));
            Assert.False(back.Complete);
            Assert.Equal(0, back.SegmentsDone);
            Assert.False(File.Exists(path + ".part"));
        }

        private string Folder(string name, string hash, bool complete, int segments, bool sceneJson = false)
        {
            string f = Path.Combine(root, name);
            Directory.CreateDirectory(f);
            var p = new ExportProgress { KeyHash = hash, Complete = complete, SegmentsDone = segments };
            p.Save(Path.Combine(f, ExportProgress.FileName));
            if (sceneJson)
            {
                File.WriteAllText(Path.Combine(f, "scene.json"), "{}");
            }
            return f;
        }

        [Fact]
        public void FindsTheNewestUnfinishedExportOfTheSameKey()
        {
            string hash = ExportProgress.Hash(Key(100));
            Folder("kk2b_20261201_100000", hash, false, 2);
            string newest = Folder("kk2b_20261202_100000", hash, false, 1);
            Folder("kk2b_20261203_100000", hash, true, 5);                    // finished
            Folder("kk2b_20261204_100000", ExportProgress.Hash(Key(99)), false, 3); // another scene or length
            Folder("kk2b_20261205_100000", hash, false, 3, sceneJson: true);   // finished, progress not updated
            string broken = Path.Combine(root, "kk2b_20261206_100000");
            Directory.CreateDirectory(broken);
            File.WriteAllText(Path.Combine(broken, ExportProgress.FileName), "{not json");
            Directory.CreateDirectory(Path.Combine(root, "other_folder"));
            Assert.Equal(newest, ExportProgress.FindResumable(root, hash));
            Assert.Null(ExportProgress.FindResumable(root, "0000000000000000"));
            Assert.Null(ExportProgress.FindResumable(Path.Combine(root, "missing"), hash));
        }

        private static void WriteSegments(string dir, IEnumerable<string> subjects, int frames, int segmentFrames, int count)
        {
            foreach (var s in subjects)
            {
                var t = new TrackSet();
                for (int f = 0; f < Math.Min(frames, count * segmentFrames); f++)
                {
                    t.BeginFrame(f);
                    t.Put("a", "x", (float)f);
                    if ((f + 1) % segmentFrames == 0 || f == frames - 1)
                    {
                        t.SaveSegment(Path.Combine(dir, Segments.FileName(s, f / segmentFrames)), new JsonObject(), f / segmentFrames);
                    }
                }
            }
        }

        [Fact]
        public void VerifyKeepsOnlyWholeLeadingSegments()
        {
            var subjects = new[] { "c00", "c01", "scene", "time" };
            WriteSegments(root, subjects, 95, 20, 5);
            var notes = new List<string>();
            Assert.Equal(5, Segments.Verify(root, subjects, 95, 20, 5, notes));
            Assert.Empty(notes);
            // Claimed fewer than are on disk: only the claimed ones count.
            Assert.Equal(3, Segments.Verify(root, subjects, 95, 20, 3, notes));

            // A segment cut short (crash while writing) and everything after it is recorded again.
            string cut = Path.Combine(root, Segments.FileName("c01", 2));
            var bytes = File.ReadAllBytes(cut);
            File.WriteAllBytes(cut, bytes.Take(bytes.Length / 2).ToArray());
            Assert.Equal(2, Segments.Verify(root, subjects, 95, 20, 5, notes));
            Assert.Contains("c01.s002.k2t", notes.Last());

            // A missing file.
            File.Delete(Path.Combine(root, Segments.FileName("time", 1)));
            Assert.Equal(1, Segments.Verify(root, subjects, 95, 20, 5, notes));
            Assert.Contains("missing", notes.Last());

            // Files of another segment length don't count.
            Assert.Equal(0, Segments.Verify(root, subjects, 95, 30, 5, notes));
        }

        [Fact]
        public void SegmentArithmetic()
        {
            Assert.Equal("c00.s000.k2t", Segments.FileName("c00", 0));
            Assert.Equal("scene.s020.k2t", Segments.FileName("scene", 20));
            Assert.Equal(21, Segments.Count(18750, 900));
            Assert.Equal(750, Segments.Length(18750, 900, 20));
            Assert.Equal(900, Segments.Length(18750, 900, 3));
            Assert.Equal(1, Segments.Count(1, 900));
            Assert.Equal(2640, Segments.PreRollStart(2700, 60));
            Assert.Equal(0, Segments.PreRollStart(30, 60));
            Assert.Equal(900, Segments.PreRollStart(900, 0));
            Assert.Equal(0L, Segments.EstimateRemaining(100, 0, 5));
            Assert.Equal(1250L, Segments.EstimateRemaining(200, 2, 10)); // 100 per segment x 10 x 1.25
            Assert.Equal("1.5 GB", Segments.Size(3L << 29));
            Assert.Equal("820 MB", Segments.Size(820L << 20));
        }

        [Fact]
        public void StableIdsGiveTheSameNumbersToTheSameThings()
        {
            var ids = new StableIds();
            ids.Seed("bgm|BGM", 0);
            ids.Seed("voice|Voice", 1);
            ids.Seed("voice|Voice", 3); // two sources with the same key keep their order
            Assert.Equal(1, ids.Take("voice|Voice"));
            Assert.Equal(4, ids.Take("new|Sound"));   // new ids after the highest seeded
            Assert.Equal(3, ids.Take("voice|Voice"));
            Assert.Equal(5, ids.Take("voice|Voice"));
            Assert.Equal(new List<int> { 0 }, ids.Unclaimed());
            int id;
            Assert.True(ids.TryTakeSeeded("bgm|BGM", out id));
            Assert.Equal(0, id);
            Assert.False(ids.TryTakeSeeded("bgm|BGM", out id));
            Assert.Empty(ids.Unclaimed());

            var fresh = new StableIds();
            Assert.Equal(0, fresh.Take("a"));
            Assert.Equal(1, fresh.Take("a"));
        }

        [Fact]
        public void SegmentHeadersMergeLikeTheAddOn()
        {
            var a = new Dictionary<string, object>
            {
                ["subject"] = "scene",
                ["lights"] = new Dictionary<string, object> { ["light:0"] = "sun", ["light:1"] = "lamp" },
                ["frame_count"] = 900.0,
            };
            var b = new Dictionary<string, object>
            {
                ["subject"] = "scene",
                ["lights"] = new Dictionary<string, object> { ["light:1"] = "lamp2", ["light:2"] = "spot" },
                ["layout"] = "x",
                ["channels"] = new List<object>(),
            };
            var m = TrackReader.MergeHeaders(new[] { a, b });
            var lights = (Dictionary<string, object>)m["lights"];
            Assert.Equal(new[] { "light:0", "light:1", "light:2" }, lights.Keys.OrderBy(k => k));
            Assert.Equal("lamp2", lights["light:1"]);
            Assert.Equal("x", m["layout"]);
            Assert.False(m.ContainsKey("channels"));
            Assert.False(m.ContainsKey("frame_count"));
        }
    }
}
