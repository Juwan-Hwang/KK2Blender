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
            var none = SceneChecks.Effects(0, 0f, false, true, new[] { 0.5019608f, 0.5019608f, 0.5019608f });
            Assert.Empty(none);
            var all = SceneChecks.Effects(3, 0.35f, true, false, new[] { 0.2f, 0.2f, 0.3f });
            Assert.Equal(4, all.Count);
            Assert.Contains(all, w => w.Contains("LUT 3") && w.Contains("0.35"));
            Assert.Contains(all, w => w.Contains("sun shafts"));
            Assert.Contains(all, w => w.Contains("shadows are off"));
        }

        [Fact]
        public void PluginNotesMatchGuidsAndNames()
        {
            var notes = SceneChecks.Plugins(new[] { "com.deathweasel.bepinex.materialeditor", "Renderer Editor", "KK_TwoLut", "com.example.other" });
            Assert.Equal(3, notes.Count);
            Assert.Contains(notes, n => n.StartsWith("Material Editor"));
            Assert.Contains(notes, n => n.StartsWith("Renderer Editor"));
            Assert.Contains(notes, n => n.StartsWith("TwoLut"));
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
