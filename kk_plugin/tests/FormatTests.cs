using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using KK2Blender.Format;
using Xunit;

namespace KK2Blender.Tests
{
    public class TrackSetTests
    {
        private static TrackReader Saved(TrackSet t, JsonObject header = null)
        {
            var ms = new MemoryStream();
            t.Save(ms, header);
            return TrackReader.Read(ms.ToArray());
        }

        private static int Bits(float f)
        {
            return BitConverter.ToInt32(BitConverter.GetBytes(f), 0);
        }

        private static float FromBits(int b)
        {
            return BitConverter.ToSingle(BitConverter.GetBytes(b), 0);
        }

        [Fact]
        public void ConstantChannelsAreStoredOnce()
        {
            var t = new TrackSet();
            for (int f = 0; f < 5; f++)
            {
                t.BeginFrame(f);
                t.Put("still", "x", new[] { 1f, 2f });
                t.Put("moving", "x", (float)f);
            }
            var r = Saved(t);
            var still = r.Find("still");
            Assert.True(still.Constant);
            Assert.Equal(5, still.Count);
            Assert.Equal(8, still.Size);
            Assert.Equal(new[] { Bits(1), Bits(2), Bits(1), Bits(2) }, r.Bits(still).Take(4).ToArray());
            var moving = r.Find("moving");
            Assert.False(moving.Constant);
            Assert.Equal(new[] { 0, 1, 2, 3, 4 }.Select(i => Bits(i)).ToArray(), r.Bits(moving));
        }

        [Fact]
        public void TheFileStartsWithMagicVersionAndHeaderOffset()
        {
            var t = new TrackSet();
            t.BeginFrame(0);
            t.Put("a", "x", 1f);
            var ms = new MemoryStream();
            t.Save(ms, new JsonObject().Set("subject", "test"));
            var bytes = ms.ToArray();
            Assert.Equal("K2T2", Encoding.ASCII.GetString(bytes, 0, 4));
            Assert.Equal(2, BitConverter.ToInt32(bytes, 4));
            long at = BitConverter.ToInt64(bytes, 8);
            string header = Encoding.UTF8.GetString(bytes, (int)at, bytes.Length - (int)at);
            Assert.StartsWith("{\"subject\":\"test\",\"k2t_version\":2,\"frame_count\":1,", header);
        }

        [Fact]
        public void AFileCutShortIsRejected()
        {
            var t = new TrackSet();
            for (int f = 0; f < 10; f++)
            {
                t.BeginFrame(f);
                t.Put("a", "x", new[] { f, -f, 0.5f * f });
            }
            var ms = new MemoryStream();
            t.Save(ms);
            var bytes = ms.ToArray();
            var unfinished = (byte[])bytes.Clone();
            Array.Clear(unfinished, 8, 8);
            Assert.Throws<InvalidDataException>(() => TrackReader.Read(unfinished));
            Assert.ThrowsAny<Exception>(() => TrackReader.Read(bytes.Take(bytes.Length - 3).ToArray()));
        }

        [Fact]
        public void LateAndMissingFramesArePaddedWithNaN()
        {
            var t = new TrackSet();
            for (int f = 0; f < 6; f++)
            {
                t.BeginFrame(f);
                if (f == 2 || f == 5)
                {
                    t.Put("late", "x", (float)f);
                }
            }
            var ch = t.Channels[0];
            Assert.Equal(2, ch.Start);
            ch.PadTo(t.FrameCount);
            Assert.Equal(4, ch.Count);
            Assert.Equal(2f, ch.At(2, 0));
            Assert.True(float.IsNaN(ch.At(3, 0)));
            Assert.True(float.IsNaN(ch.At(4, 0)));
            Assert.Equal(5f, ch.At(5, 0));
            Assert.True(float.IsNaN(ch.At(0, 0)));
        }

        [Fact]
        public void SpilledChannelsMatchInMemoryOnes()
        {
            var dir = Path.Combine(Path.GetTempPath(), "k2t_spill_" + Guid.NewGuid().ToString("N"));
            byte[] Record(bool spill)
            {
                var t = new TrackSet();
                if (spill)
                {
                    t.SpillTo(dir);
                }
                for (int f = 0; f < 3000; f++)
                {
                    t.BeginFrame(f);
                    var wide = new float[7000];
                    wide[f % 7000] = f;
                    t.Put("wide", "points", wide);
                    t.Put("still", "x", new[] { 3f, 4f });
                    if (f >= 10 && f < 2000)
                    {
                        t.Put("late", "x", (float)f);
                    }
                }
                Assert.Equal(1234f, t.Channels[0].At(1234, 1234));
                Assert.Equal(15f, t.Channels[2].At(15, 0));
                var ms = new MemoryStream();
                t.Save(ms);
                t.Dispose();
                return ms.ToArray();
            }
            var a = Record(false);
            var b = Record(true);
            Assert.Equal(a, b);
            Assert.Empty(Directory.GetFiles(dir));
            Directory.Delete(dir);
        }

        [Fact]
        public void ConstantChannelsNeverReachTheScratchFile()
        {
            var dir = Path.Combine(Path.GetTempPath(), "k2t_still_" + Guid.NewGuid().ToString("N"));
            var t = new TrackSet();
            t.SpillTo(dir);
            var wide = new float[20000];
            wide[7] = 1.5f;
            for (int f = 0; f < 500; f++)
            {
                t.BeginFrame(f);
                t.Put("bone:still", "matrix", new float[] { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0 });
                t.Put("cloth:still", "vertices", wide);
            }
            Assert.Equal(0L, new FileInfo(Directory.GetFiles(dir)[0]).Length);
            var r = Saved(t);
            Assert.True(r.Find("cloth:still").Constant);
            Assert.Equal(80000L, r.Find("cloth:still").Size);
            t.Dispose();
            Directory.Delete(dir, true);
        }

        [Fact]
        public void ConstantMeansBitIdentical()
        {
            // 0.0 and -0.0 compare equal as floats but are different bits; so are NaNs with other payloads.
            var t = new TrackSet();
            for (int f = 0; f < 4; f++)
            {
                t.BeginFrame(f);
                t.Put("zero", "x", f == 2 ? -0f : 0f);
                t.Put("nan", "x", FromBits(f == 3 ? 0x7FC00001 : 0x7FC00000));
                t.Put("same", "x", -0f);
            }
            var r = Saved(t);
            Assert.False(r.Find("zero").Constant);
            Assert.False(r.Find("nan").Constant);
            Assert.True(r.Find("same").Constant);
            Assert.Equal(new[] { 0, 0, unchecked((int)0x80000000), 0 }, r.Bits(r.Find("zero")));
            Assert.Equal(new[] { 0x7FC00000, 0x7FC00000, 0x7FC00000, 0x7FC00001 }, r.Bits(r.Find("nan")));
            Assert.Equal(Enumerable.Repeat(unchecked((int)0x80000000), 4).ToArray(), r.Bits(r.Find("same")));
        }

        /// <summary>Tricky floats: signed zeros, NaN payloads, infinities, subnormals, tiny steps, big jumps.</summary>
        internal static float[] TrickyRecord(Random rng, int f, int width)
        {
            var r = new float[width];
            for (int c = 0; c < width; c++)
            {
                switch ((c + f / 7) % 9)
                {
                    case 0: r[c] = (float)Math.Sin(f * 0.01 + c); break;
                    case 1: r[c] = f % 5 == 0 ? -0f : 0f; break;
                    case 2: r[c] = FromBits(0x7FC00000 | (f % 3)); break;
                    case 3: r[c] = f % 2 == 0 ? float.PositiveInfinity : float.NegativeInfinity; break;
                    case 4: r[c] = FromBits(1 + f % 4); break; // subnormal
                    case 5: r[c] = (float)(rng.NextDouble() * 2e6 - 1e6); break;
                    case 6: r[c] = 1f + f * 1e-7f; break;
                    case 7: r[c] = FromBits(rng.Next()); break; // any bits at all
                    default: r[c] = 0.25f; break;
                }
            }
            return r;
        }

        [Fact]
        public void EncodedChannelsDecodeToTheExactBits()
        {
            foreach (int width in new[] { 1, 3, 12, 37, 70000 })
            {
                var rng = new Random(width);
                var expected = new List<int>();
                var encoded = new TrackSet();
                var plain = new TrackSet { Encode = false };
                int frames = width > 1000 ? 9 : 400;
                for (int f = 0; f < frames; f++)
                {
                    var rec = TrickyRecord(rng, f, width);
                    expected.AddRange(rec.Select(Bits));
                    encoded.BeginFrame(f);
                    plain.BeginFrame(f);
                    encoded.Put("c", "x", rec);
                    plain.Put("c", "x", rec);
                }
                var re = Saved(encoded);
                var rp = Saved(plain);
                Assert.Equal("xor4", re.Find("c").Encoding);
                Assert.Equal("raw", rp.Find("c").Encoding);
                Assert.Equal(expected.ToArray(), re.Bits(re.Find("c")));
                Assert.Equal(expected.ToArray(), rp.Bits(rp.Find("c")));
            }
        }

        [Fact]
        public void SmoothMotionEncodesSmaller()
        {
            var t = new TrackSet();
            for (int f = 0; f < 900; f++)
            {
                t.BeginFrame(f);
                // A bone swaying slowly, and one standing still half the time.
                float a = (float)Math.Sin(f * 0.02);
                t.Put("bone:sway", "matrix", new float[] { 1, 0, 0, a, 0, 1, 0, 1.2f, 0, 0, 1, 0.1f * a });
                float b = f < 450 ? 0.5f : (float)Math.Cos(f * 0.03);
                t.Put("bone:rest", "matrix", new float[] { b, 0, 0, 0, 0, 1, 0, 0, 0, 0, b, 0 });
            }
            var r = Saved(t);
            long raw = 900L * 12 * 4;
            Assert.True(r.Find("bone:sway").Size < raw * 0.6, "sway " + r.Find("bone:sway").Size);
            Assert.True(r.Find("bone:rest").Size < raw * 0.35, "rest " + r.Find("bone:rest").Size);
        }

        [Fact]
        public void IncompressibleChunksFallBackToRaw()
        {
            var t = new TrackSet();
            var rng = new Random(3);
            for (int f = 0; f < 300; f++)
            {
                t.BeginFrame(f);
                var rec = new float[16];
                for (int c = 0; c < 16; c++)
                {
                    rec[c] = FromBits(rng.Next() | 0x01010101);
                }
                t.Put("noise", "x", rec);
            }
            var r = Saved(t);
            var ch = r.Find("noise");
            Assert.Equal(300L * 16 * 4 + 8, ch.Size); // one chunk: 8 bytes of chunk header, then raw floats
        }

        /// <summary>Joins segment files the way the add-on does: frames before a channel first appears are
        /// absent (null); frames of a later segment without the channel are padding (writer NaN).</summary>
        internal static Dictionary<string, int?[]> Join(IList<TrackReader> segments, int total)
        {
            var result = new Dictionary<string, int?[]>();
            int at = 0;
            foreach (var s in segments)
            {
                foreach (var c in s.Channels)
                {
                    int?[] rows;
                    if (!result.TryGetValue(c.Name, out rows))
                    {
                        rows = new int?[total * c.Width];
                        result[c.Name] = rows;
                    }
                    var bits = s.Bits(c);
                    for (int i = 0; i < bits.Length; i++)
                    {
                        rows[(at + c.Start) * c.Width + i] = bits[i];
                    }
                }
                foreach (var kv in result)
                {
                    if (s.Find(kv.Key) == null)
                    {
                        int width = kv.Value.Length / total;
                        bool started = false;
                        for (int i = 0; i < at * width && !started; i++)
                        {
                            started = kv.Value[i].HasValue;
                        }
                        if (started)
                        {
                            for (int i = at * width; i < (at + s.FrameCount) * width; i++)
                            {
                                kv.Value[i] = TrackSet.PadBits;
                            }
                        }
                    }
                }
                at += s.FrameCount;
            }
            return result;
        }

        internal static Dictionary<string, int?[]> Whole(TrackReader r)
        {
            var result = new Dictionary<string, int?[]>();
            foreach (var c in r.Channels)
            {
                var rows = new int?[r.FrameCount * c.Width];
                var bits = r.Bits(c);
                for (int i = 0; i < bits.Length; i++)
                {
                    rows[c.Start * c.Width + i] = bits[i];
                }
                result[c.Name] = rows;
            }
            return result;
        }

        /// <summary>A scene to record: channels that start late, stop, come back, change width, stay still.</summary>
        internal static void RecordFrame(TrackSet t, Random rng, int f)
        {
            t.Put("bone:a", "matrix", TrickyRecord(rng, f, 12));
            t.Put("still", "x", new[] { 3f, -0f });
            if (f >= 5)
            {
                t.Put("late", "x", new float[] { f, -f });
            }
            if (f < 9 || f >= 30)
            {
                t.Put("gone_and_back", "x", (float)f);
            }
            if (f < 4)
            {
                t.Put("early_only", "x", 1f);
            }
            if (f >= 17 && f < 19)
            {
                t.Put("blip", "x", FromBits(0x7FC00002));
            }
            // An outfit swap puts a mesh with another shape count at the same path.
            int n = f < 12 ? 3 : 5;
            string name = "shape:o_body";
            int width;
            if (t.WidthOf(name, out width) && width != n)
            {
                name += "@" + n;
            }
            var w = new float[n];
            for (int i = 0; i < n; i++)
            {
                w[i] = (f * 7 + i) % 100;
            }
            t.Put(name, "weights", w);
        }

        [Fact]
        public void SegmentsJoinToTheSameBitsAsOneFile()
        {
            const int total = 41;
            foreach (int segment in new[] { 1, 4, 7, 40, 41 })
            {
                var whole = new TrackSet();
                var parts = new TrackSet();
                var rngA = new Random(9);
                var rngB = new Random(9);
                var files = new List<TrackReader>();
                for (int f = 0; f < total; f++)
                {
                    whole.BeginFrame(f);
                    RecordFrame(whole, rngA, f);
                    parts.BeginFrame(f);
                    RecordFrame(parts, rngB, f);
                    if ((f + 1) % segment == 0 || f == total - 1)
                    {
                        var ms = new MemoryStream();
                        parts.SaveSegment(ms, new JsonObject(), files.Count);
                        files.Add(TrackReader.Read(ms.ToArray()));
                    }
                }
                var expected = Whole(Saved(whole));
                var joined = Join(files, total);
                Assert.Equal(expected.Keys.OrderBy(k => k), joined.Keys.OrderBy(k => k));
                foreach (var kv in expected)
                {
                    Assert.Equal(kv.Value, joined[kv.Key]);
                }
                Assert.Equal(0, Convert.ToInt32(((Dictionary<string, object>)files[0].Header["segment"])["first_frame"]));
            }
        }

        [Fact]
        public void AResumedRecordingContinuesTheSegments()
        {
            // Run 1 writes segments 0 and 1 (frames 0..19) then stops; run 2 knows their channels and
            // starts at frame 20. The joined result equals one uninterrupted recording.
            const int total = 35;
            var rng = new Random(4);
            var records = new List<Action<TrackSet>>();
            var whole = new TrackSet();
            var files = new List<TrackReader>();
            var run1 = new TrackSet();
            var rngWhole = new Random(4);
            for (int f = 0; f < 20; f++)
            {
                run1.BeginFrame(f);
                RecordFrame(run1, rng, f);
                if ((f + 1) % 10 == 0)
                {
                    var ms = new MemoryStream();
                    run1.SaveSegment(ms, new JsonObject(), files.Count);
                    files.Add(TrackReader.Read(ms.ToArray()));
                }
            }
            var run2 = new TrackSet();
            foreach (var file in files)
            {
                foreach (var c in file.Channels)
                {
                    run2.Know(c.Name, c.Width);
                }
            }
            run2.StartAt(20);
            for (int f = 20; f < total; f++)
            {
                run2.BeginFrame(f);
                RecordFrame(run2, rng, f);
                if ((f + 1) % 10 == 0 || f == total - 1)
                {
                    var ms = new MemoryStream();
                    run2.SaveSegment(ms, new JsonObject(), files.Count);
                    files.Add(TrackReader.Read(ms.ToArray()));
                }
            }
            for (int f = 0; f < total; f++)
            {
                whole.BeginFrame(f);
                RecordFrame(whole, rngWhole, f);
            }
            var expected = Whole(Saved(whole));
            var joined = Join(files, total);
            Assert.Equal(expected.Keys.OrderBy(k => k), joined.Keys.OrderBy(k => k));
            foreach (var kv in expected)
            {
                Assert.Equal(kv.Value, joined[kv.Key]);
            }
            Assert.Equal(20, Convert.ToInt32(((Dictionary<string, object>)files[2].Header["segment"])["first_frame"]));
        }

        [Fact]
        public void AKnownWidthCantChange()
        {
            var t = new TrackSet();
            t.Know("shape:x", 3);
            t.StartAt(5);
            t.BeginFrame(5);
            Assert.Throws<InvalidOperationException>(() => t.Put("shape:x", "weights", new float[4]));
            Assert.Throws<InvalidOperationException>(() => t.BeginFrame(7));
        }

        [Fact]
        public void HeaderOnlyReadChecksTheFile()
        {
            var dir = Path.Combine(Path.GetTempPath(), "k2t_hdr_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            var t = new TrackSet();
            for (int f = 0; f < 50; f++)
            {
                t.BeginFrame(f);
                t.Put("a", "x", new[] { f * 0.1f, 2f });
            }
            string path = Path.Combine(dir, "c00.s000.k2t");
            t.SaveSegment(path, new JsonObject().Set("subject", "character"), 0);
            Assert.False(File.Exists(path + ".part"));
            var r = TrackReader.ReadHeader(path);
            Assert.Equal(50, r.FrameCount);
            Assert.Equal("character", r.Header["subject"]);
            var bytes = File.ReadAllBytes(path);
            File.WriteAllBytes(path, bytes.Take(20).ToArray());
            Assert.ThrowsAny<Exception>(() => TrackReader.ReadHeader(path));
            Directory.Delete(dir, true);
        }

        [Fact]
        public void TrailingFramesArePaddedOnSave()
        {
            var t = new TrackSet();
            for (int f = 0; f < 4; f++)
            {
                t.BeginFrame(f);
                if (f < 2)
                {
                    t.Put("gone", "x", (float)f);
                }
            }
            var r = Saved(t);
            var c = r.Find("gone");
            Assert.Equal(4, c.Count);
            Assert.Equal(TrackSet.PadBits, r.Bits(c)[3]);
        }

        [Fact]
        public void ReadsFormatOneFiles()
        {
            // A format 1 file as 0.1.9 wrote it: magic, padded header length, header, raw floats.
            string header = "{\"frame_count\":2,\"channels\":[{\"name\":\"a\",\"kind\":\"x\",\"width\":1,\"start\":0,\"count\":2,\"constant\":false,\"offset\":0}]}";
            while (header.Length % 4 != 0)
            {
                header += " ";
            }
            var ms = new MemoryStream();
            var w = new BinaryWriter(ms);
            w.Write(Encoding.ASCII.GetBytes("K2T1"));
            w.Write((uint)header.Length);
            w.Write(Encoding.ASCII.GetBytes(header));
            w.Write(1.5f);
            w.Write(-2f);
            var r = TrackReader.Read(ms.ToArray());
            Assert.Equal(1, r.Version);
            Assert.Equal(new[] { Bits(1.5f), Bits(-2f) }, r.Bits(r.Find("a")));
        }

        [Fact]
        public void FramesMustBeInOrder()
        {
            var t = new TrackSet();
            t.BeginFrame(0);
            Assert.Throws<InvalidOperationException>(() => t.BeginFrame(2));
        }

        [Fact]
        public void ARecordCantBeWrittenTwice()
        {
            var t = new TrackSet();
            t.BeginFrame(0);
            t.Put("a", "x", 1f);
            Assert.Throws<ArgumentException>(() => t.Put("a", "x", 2f));
        }

        [Fact]
        public void WidthMustMatch()
        {
            var t = new TrackSet();
            t.BeginFrame(0);
            t.Put("a", "x", new[] { 1f, 2f });
            t.BeginFrame(1);
            Assert.Throws<InvalidOperationException>(() => t.Put("a", "x", new[] { 1f }));
        }

        /// <summary>Writes a sample file for the Python reader's cross-check (tests/python).</summary>
        [Fact]
        public void MarksMaterialsThatFollowTheItemAlpha()
        {
            var b = new GlbBuilder();
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "fade", AlphaMode = "BLEND", ItemAlpha = true });
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "lit", Lightmap = 0, ItemAlpha = true });
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "plain" });
            var mesh = new GlbBuilder.MeshSpec { Name = "tri", Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 } };
            mesh.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 }, Material = 0 });
            b.AddNode(mesh, new float[] { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 });
            byte[] glb = b.Build();
            string json = Encoding.UTF8.GetString(glb, 20, (int)BitConverter.ToUInt32(glb, 12));
            Assert.Contains("\"name\":\"fade\",\"pbrMetallicRoughness\"", json);
            Assert.Contains("\"extras\":{\"kk2b_item_alpha\":true}", json);
            Assert.Contains("\"extras\":{\"kk2b_lightmap\":\"rgbm\",\"kk2b_item_alpha\":true}", json);
            Assert.Equal(2, json.Split(new[] { "kk2b_item_alpha" }, StringSplitOptions.None).Length - 1);
        }

        [Fact]
        public void WritesTheCrossCheckSample()
        {
            string dir = Environment.GetEnvironmentVariable("K2T_SAMPLE_DIR");
            if (string.IsNullOrEmpty(dir))
            {
                return;
            }
            Directory.CreateDirectory(dir);
            var t = new TrackSet();
            for (int f = 0; f < 3; f++)
            {
                t.BeginFrame(f);
                t.Put("bone:a/b", "matrix", new float[] { 1, 0, 0, f, 0, 1, 0, 0, 0, 0, 1, 0 });
                t.Put("still", "bool", 1f);
                if (f >= 1)
                {
                    t.Put("late", "x", new float[] { f, -f });
                }
            }
            t.Save(Path.Combine(dir, "sample.k2t"), new JsonObject().Set("subject", "test").Set("text", "ü \"quoted\""));

            // Segments and one whole file of the same recording, plain and encoded, for tests/python
            // to prove the add-on's reader restores the same bits from each.
            string seg = Path.Combine(dir, "segments");
            if (Directory.Exists(seg))
            {
                Directory.Delete(seg, true);
            }
            Directory.CreateDirectory(seg);
            const int total = 41;
            foreach (bool encode in new[] { false, true })
            {
                string tag = encode ? "xor4" : "raw";
                var whole = new TrackSet { Encode = encode };
                var parts = new TrackSet { Encode = encode };
                var rngA = new Random(9);
                var rngB = new Random(9);
                int index = 0;
                for (int f = 0; f < total; f++)
                {
                    whole.BeginFrame(f);
                    RecordFrame(whole, rngA, f);
                    parts.BeginFrame(f);
                    RecordFrame(parts, rngB, f);
                    if ((f + 1) % 7 == 0 || f == total - 1)
                    {
                        parts.SaveSegment(Path.Combine(seg, tag + ".s" + index.ToString("000") + ".k2t"),
                            new JsonObject().Set("subject", "test").Set("renderers", new JsonObject().Set("r" + index, index)), index);
                        index++;
                    }
                }
                whole.Save(Path.Combine(seg, tag + ".whole.k2t"), new JsonObject().Set("subject", "test"));
            }
            // The exact bits of a tricky wide channel, for a byte-level check.
            var rng = new Random(5);
            var tricky = new TrackSet();
            var expected = new MemoryStream();
            for (int f = 0; f < 50; f++)
            {
                var rec = TrickyRecord(rng, f, 37);
                foreach (var v in rec)
                {
                    expected.Write(BitConverter.GetBytes(v), 0, 4);
                }
                tricky.BeginFrame(f);
                tricky.Put("tricky", "x", rec);
            }
            tricky.Save(Path.Combine(seg, "tricky.k2t"));
            File.WriteAllBytes(Path.Combine(seg, "tricky.bin"), expected.ToArray());
        }
    }

    public class GlbTests
    {
        private static GlbBuilder Triangle()
        {
            var b = new GlbBuilder();
            int img = b.AddImage(new byte[] { 0x89, 0x50, 0x4E, 0x47, 1, 2, 3 });
            int mat = b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "m", Texture = img, AlphaMode = "MASK" });
            var mesh = new GlbBuilder.MeshSpec
            {
                Name = "tri",
                Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 },
                Normals = new float[] { 0, 0, 1, 0, 0, 1, 0, 0, 1 },
                Uvs = new float[] { 0, 0, 1, 0, 0, 1 },
            };
            mesh.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 }, Material = mat });
            b.AddNode(mesh, new float[] { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 2, 0, 0, 1 });
            return b;
        }

        [Fact]
        public void WritesAValidContainer()
        {
            byte[] glb = Triangle().Build();
            Assert.Equal(0x46546C67u, BitConverter.ToUInt32(glb, 0));
            Assert.Equal(2u, BitConverter.ToUInt32(glb, 4));
            Assert.Equal((uint)glb.Length, BitConverter.ToUInt32(glb, 8));
            uint jsonLength = BitConverter.ToUInt32(glb, 12);
            Assert.Equal(0u, jsonLength % 4);
            string json = Encoding.UTF8.GetString(glb, 20, (int)jsonLength);
            Assert.Contains("\"alphaMode\":\"MASK\"", json);
            Assert.Contains("\"min\":[0,0,0]", json);
            int binHeader = 20 + (int)jsonLength;
            Assert.Equal(0x004E4942u, BitConverter.ToUInt32(glb, binHeader + 4));
            Assert.Equal(0u, BitConverter.ToUInt32(glb, binHeader) % 4);
        }

        [Fact]
        public void MarksMaterialsThatFollowTheItemAlpha()
        {
            var b = new GlbBuilder();
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "fade", AlphaMode = "BLEND", ItemAlpha = true });
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "lit", Lightmap = 0, ItemAlpha = true });
            b.AddMaterial(new GlbBuilder.MaterialSpec { Name = "plain" });
            var mesh = new GlbBuilder.MeshSpec { Name = "tri", Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 } };
            mesh.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 }, Material = 0 });
            b.AddNode(mesh, new float[] { 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1 });
            byte[] glb = b.Build();
            string json = Encoding.UTF8.GetString(glb, 20, (int)BitConverter.ToUInt32(glb, 12));
            Assert.Contains("\"name\":\"fade\",\"pbrMetallicRoughness\"", json);
            Assert.Contains("\"extras\":{\"kk2b_item_alpha\":true}", json);
            Assert.Contains("\"extras\":{\"kk2b_lightmap\":\"rgbm\",\"kk2b_item_alpha\":true}", json);
            Assert.Equal(2, json.Split(new[] { "kk2b_item_alpha" }, StringSplitOptions.None).Length - 1);
        }

        [Fact]
        public void WritesTheCrossCheckSample()
        {
            string dir = Environment.GetEnvironmentVariable("K2T_SAMPLE_DIR");
            if (string.IsNullOrEmpty(dir))
            {
                return;
            }
            Directory.CreateDirectory(dir);
            File.WriteAllBytes(Path.Combine(dir, "sample.glb"), Triangle().Build());
        }
    }

    public class JsonWriterTests
    {
        [Fact]
        public void WritesNestedValuesInOrder()
        {
            var o = new JsonObject().Set("b", 1).Set("a", new object[] { 1.5f, true, null, "x" }).Set("c", new JsonObject().Set("d", float.NaN));
            Assert.Equal("{\"b\":1,\"a\":[1.5,true,null,\"x\"],\"c\":{\"d\":null}}", JsonWriter.Write(o, false));
        }

        [Fact]
        public void EscapesStrings()
        {
            Assert.Equal("\"a\\\"b\\\\c\\n\\u0001\"", JsonWriter.Write("a\"b\\c\n\u0001", false));
        }

        [Fact]
        public void UsesInvariantCulture()
        {
            var saved = System.Threading.Thread.CurrentThread.CurrentCulture;
            try
            {
                System.Threading.Thread.CurrentThread.CurrentCulture = new System.Globalization.CultureInfo("de-DE");
                Assert.Equal("[0.25]", JsonWriter.Write(new[] { 0.25f }, false));
            }
            finally
            {
                System.Threading.Thread.CurrentThread.CurrentCulture = saved;
            }
        }
    }
}
