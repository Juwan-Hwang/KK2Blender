using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using KK2Blender.Format;
using KK2Blender.Format.Bundle;
using Xunit;

namespace KK2Blender.Tests
{
    /// <summary>0.1.7 Studio coverage: per-renderer marks and item material extras in the props' glb, the
    /// item tracks' layouts, and the scene section of the export self-check.</summary>
    public class CoverageTests
    {
        private static string GlbJson(byte[] glb)
        {
            return Encoding.UTF8.GetString(glb, 20, (int)BitConverter.ToUInt32(glb, 12));
        }

        [Fact]
        public void WritesNodeAndMaterialExtras()
        {
            var b = new GlbBuilder();
            b.AddMaterial(new GlbBuilder.MaterialSpec
            {
                Name = "body", ItemAlpha = true,
                Extras = new JsonObject().Set("kk2b_shader", "Shader Forge/main_item_studio").Set("kk2b_color1", true)
                    .Set("kk2b_tint", new[] { 1f, 0.5f, 0f, 1f }),
            });
            var shown = new GlbBuilder.MeshSpec { Name = "a", Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 } };
            shown.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 }, Material = 0 });
            shown.Extras = new JsonObject().Set("kk2b_renderer", 0).Set("kk2b_active", true);
            var hidden = new GlbBuilder.MeshSpec { Name = "b", Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 } };
            hidden.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 }, Material = 0 });
            hidden.Extras = new JsonObject().Set("kk2b_renderer", 3).Set("kk2b_active", false);
            b.AddNode(shown, null);
            b.AddNode(hidden, null);
            var doc = (Dictionary<string, object>)JsonReader.Parse(GlbJson(b.Build()));
            var nodes = (List<object>)doc["nodes"];
            var e1 = (Dictionary<string, object>)((Dictionary<string, object>)nodes[1])["extras"];
            Assert.Equal(3.0, Convert.ToDouble(e1["kk2b_renderer"]));
            Assert.Equal(false, e1["kk2b_active"]);
            var mat = (Dictionary<string, object>)((List<object>)doc["materials"])[0];
            var me = (Dictionary<string, object>)mat["extras"];
            Assert.Equal(true, me["kk2b_item_alpha"]);
            Assert.Equal("Shader Forge/main_item_studio", me["kk2b_shader"]);
            Assert.Equal(true, me["kk2b_color1"]);
            Assert.Equal(4, ((List<object>)me["kk2b_tint"]).Count);
        }

        [Fact]
        public void NodeWithoutExtrasHasNone()
        {
            var b = new GlbBuilder();
            var m = new GlbBuilder.MeshSpec { Name = "a", Positions = new float[] { 0, 0, 0, 1, 0, 0, 0, 1, 0 } };
            m.Primitives.Add(new GlbBuilder.Primitive { Indices = new[] { 0, 1, 2 } });
            b.AddNode(m, null);
            Assert.DoesNotContain("extras", GlbJson(b.Build()));
        }

        [Fact]
        public void BoolsTrackPerRendererRoundTrips()
        {
            var t = new TrackSet();
            for (int f = 0; f < 4; f++)
            {
                t.BeginFrame(f);
                t.Put("item:5:vis", "bools", new float[] { 1, f < 2 ? 1 : 0, 0 });
                var mat = new float[43];
                mat[36] = f * 0.5f; // emission power
                t.Put("item:5:mat", "item_material", mat);
            }
            Channel vis;
            Assert.True(t.TryGet("item:5:vis", out vis));
            Assert.Equal(3, vis.Width);
            Assert.False(vis.IsConstant());
            Assert.Equal(0f, vis.At(3, 1));
            Assert.Equal(1f, vis.At(1, 1));
            Channel mat2;
            Assert.True(t.TryGet("item:5:mat", out mat2));
            Assert.Equal(43, mat2.Width);
            Assert.Equal(1.5f, mat2.At(3, 36));
        }

        [Fact]
        public void SceneEffectsNotes()
        {
            // 0.1.8 exports the LUTs, ambient shadow and line width: only what stays approximate is noted.
            var none = SceneChecks.Effects(3, 0.35f, false, true, new[] { 0.2f, 0.2f, 0.3f });
            Assert.Empty(none);
            var all = SceneChecks.Effects(true, false, true, true, true);
            Assert.Equal(4, all.Count);
            Assert.Contains(all, w => w.Contains("sun shafts are approximated"));
            Assert.Contains(all, w => w.Contains("shadows are off"));
            Assert.Contains(all, w => w.Contains("tonemapping"));
            Assert.Contains(all, w => w.Contains("mask"));
            // Amplify's linear-space pass is reproduced by the add-on: no note on the colour space.
            Assert.DoesNotContain(all, w => w.Contains("colour space"));
            Assert.DoesNotContain(all, w => w.Contains("not exported"));
        }

        [Fact]
        public void WavIsSixteenBitPcm()
        {
            var wav = Wav.Encode(new[] { 0f, 1f, -1f, 0.5f, 2f, float.NaN }, 2, 22050);
            Assert.Equal("RIFF", Encoding.ASCII.GetString(wav, 0, 4));
            Assert.Equal("WAVE", Encoding.ASCII.GetString(wav, 8, 4));
            Assert.Equal(44 + 12, wav.Length);
            Assert.Equal(wav.Length - 8, BitConverter.ToInt32(wav, 4));
            Assert.Equal(1, BitConverter.ToInt16(wav, 20));
            Assert.Equal(2, BitConverter.ToInt16(wav, 22));
            Assert.Equal(22050, BitConverter.ToInt32(wav, 24));
            Assert.Equal(22050 * 4, BitConverter.ToInt32(wav, 28));
            Assert.Equal(16, BitConverter.ToInt16(wav, 34));
            Assert.Equal(12, BitConverter.ToInt32(wav, 40));
            Assert.Equal(new short[] { 0, 32767, -32767, 16384, 32767, 0 },
                Enumerable.Range(0, 6).Select(i => BitConverter.ToInt16(wav, 44 + i * 2)).ToArray());
            Assert.Throws<ArgumentException>(() => Wav.Encode(new float[2], 0, 44100));
        }

        [Fact]
        public void AudioNotes()
        {
            Assert.Empty(SceneChecks.Audio(null));
            Assert.Empty(SceneChecks.Audio(new JsonObject().Set("sources", new JsonObject())));
            var noMixer = new JsonObject().Set("sources", new JsonObject().Set("audio:0", new JsonObject().Set("name", "a").Set("mixer_group", null)));
            Assert.Empty(SceneChecks.Audio(noMixer));
            var mixer = new JsonObject().Set("sources", new JsonObject().Set("audio:0", new JsonObject().Set("name", "BGM").Set("mixer_group", "BGM")));
            Assert.Single(SceneChecks.Audio(mixer));
        }

        [Fact]
        public void PluginNotesMatchGuidsAndNames()
        {
            var notes = SceneChecks.Plugins(new[] { "com.deathweasel.bepinex.materialeditor", "Renderer Editor", "KK_TwoLut", "com.example.other" });
            Assert.Equal(3, notes.Count);
            Assert.Contains(notes, n => n.StartsWith("Material Editor"));
            Assert.Contains(notes, n => n.StartsWith("Renderer Editor"));
            Assert.Contains(notes, n => n.StartsWith("TwoLut") && n.Contains("exported"));
            Assert.Contains(notes, n => n.StartsWith("Renderer Editor") && n.Contains("shadow casting are captured"));
            Assert.Empty(SceneChecks.Plugins(new string[0]));
        }

        [Fact]
        public void DiagnosticsCarryTheSceneSection()
        {
            var d = new Diagnostics { Exporter = "KK2Blender 0.1.7" };
            d.Scene.Add("sun shafts are not exported");
            var json = (Dictionary<string, object>)JsonReader.Parse(JsonWriter.Write(d.ToJson()));
            Assert.Equal("sun shafts are not exported", ((List<object>)json["scene"])[0]);
            Assert.Contains("Scene\n  sun shafts are not exported", d.Summary());
            Assert.Empty((List<object>)((Dictionary<string, object>)JsonReader.Parse(JsonWriter.Write(new Diagnostics().ToJson())))["scene"]);
        }
    }
}
