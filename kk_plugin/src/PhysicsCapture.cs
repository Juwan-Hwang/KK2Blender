using System;
using System.Collections.Generic;
using KK2Blender.Format;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// The settings of the game's physics and effects, read once per component, for the add-on's
    /// experimental Blender alternatives (docs/bake-format.md, "Physics and particle settings"). The bake
    /// itself still records what the game simulated; these only let Blender simulate it again.
    /// <list type="bullet">
    /// <item>Unity Cloth: per-vertex constraints (max distance, collision sphere distance) and the cloth's
    /// stiffness, damping, friction, gravity, accelerations and colliders.</item>
    /// <item>Dynamic bones (DynamicBone, DynamicBone_Ver01, DynamicBone_Ver02): each chain's particles as the
    /// component resolved them (transform, parent, damping, elasticity, stiffness, inert, radius, so the
    /// distribution curves are already applied), gravity, force, end offset and colliders.</item>
    /// <item>Particle systems: main module, emission, shape, colour and size over lifetime, renderer material.</item>
    /// </list>
    /// Transforms are named by the caller (a character's bone path, or an item- or map-relative path).
    /// </summary>
    internal static class PhysicsCapture
    {
        private static object V(Vector3 v)
        {
            return new object[] { v.x, v.y, v.z };
        }

        // ---- Unity Cloth ---------------------------------------------------------------------------

        public static JsonObject Cloth(Cloth cloth, Func<Transform, string> name)
        {
            var coefficients = cloth.coefficients;
            var maxDistance = new List<object>(coefficients != null ? coefficients.Length : 0);
            var sphereDistance = new List<object>(maxDistance.Capacity);
            if (coefficients != null)
            {
                foreach (var c in coefficients)
                {
                    maxDistance.Add(c.maxDistance);
                    sphereDistance.Add(c.collisionSphereDistance);
                }
            }
            var capsules = new List<object>();
            if (cloth.capsuleColliders != null)
            {
                foreach (var c in cloth.capsuleColliders)
                {
                    if (c != null)
                    {
                        capsules.Add(new JsonObject()
                            .Set("transform", name(c.transform))
                            .Set("center", V(c.center))
                            .Set("radius", c.radius)
                            .Set("height", c.height)
                            .Set("direction", c.direction));
                    }
                }
            }
            var spheres = new List<object>();
            if (cloth.sphereColliders != null)
            {
                foreach (var pair in cloth.sphereColliders)
                {
                    spheres.Add(new JsonObject()
                        .Set("first", Sphere(pair.first, name))
                        .Set("second", Sphere(pair.second, name)));
                }
            }
            return new JsonObject()
                .Set("vertex_count", maxDistance.Count)
                .Set("max_distance", maxDistance)
                .Set("collision_sphere_distance", sphereDistance)
                .Set("stretching_stiffness", cloth.stretchingStiffness)
                .Set("bending_stiffness", cloth.bendingStiffness)
                .Set("damping", cloth.damping)
                .Set("friction", cloth.friction)
                .Set("use_gravity", cloth.useGravity)
                .Set("external_acceleration", V(cloth.externalAcceleration))
                .Set("random_acceleration", V(cloth.randomAcceleration))
                .Set("world_velocity_scale", cloth.worldVelocityScale)
                .Set("world_acceleration_scale", cloth.worldAccelerationScale)
                .Set("sleep_threshold", cloth.sleepThreshold)
                .Set("capsule_colliders", capsules)
                .Set("sphere_colliders", spheres);
        }

        private static JsonObject Sphere(SphereCollider s, Func<Transform, string> name)
        {
            if (s == null)
            {
                return null;
            }
            return new JsonObject().Set("transform", name(s.transform)).Set("center", V(s.center)).Set("radius", s.radius);
        }

        // ---- Dynamic bones -------------------------------------------------------------------------

        private static JsonObject Collider(DynamicBoneCollider c, Func<Transform, string> name)
        {
            return new JsonObject()
                .Set("transform", name(c.transform))
                .Set("center", V(c.m_Center))
                .Set("radius", c.m_Radius)
                .Set("height", c.m_Height)
                .Set("direction", c.m_Direction.ToString().ToLowerInvariant())
                .Set("bound", c.m_Bound.ToString().ToLowerInvariant())
                .Set("enabled", c.enabled && c.gameObject.activeInHierarchy);
        }

        private static List<object> Colliders<T>(IEnumerable<T> list, Func<Transform, string> name) where T : class
        {
            var output = new List<object>();
            if (list == null)
            {
                return output;
            }
            foreach (var c in list)
            {
                var sphere = c as DynamicBoneCollider;
                if (sphere != null)
                {
                    output.Add(Collider(sphere, name));
                }
            }
            return output;
        }

        private static object Q(Quaternion q)
        {
            return new object[] { q.x, q.y, q.z, q.w };
        }

        private static JsonObject Particle(Transform t, int parent, float damping, float elasticity, float stiffness, float inert, float radius,
            Vector3 endOffset, Vector3 initPosition, Quaternion initRotation, Vector3 initScale, Func<Transform, string> name)
        {
            return new JsonObject()
                .Set("init_local_position", V(initPosition))
                .Set("init_local_rotation", Q(initRotation))
                .Set("init_local_scale", V(initScale))
                .Set("child_count", t != null ? t.childCount : 0)
                .Set("transform", t != null ? name(t) : null)
                .Set("parent", parent)
                .Set("damping", damping)
                .Set("elasticity", elasticity)
                .Set("stiffness", stiffness)
                .Set("inert", inert)
                .Set("radius", radius)
                .Set("end_offset", t == null ? V(endOffset) : null);
        }

        // DynamicBone and DynamicBone_Ver01 keep their particles (a private nested class) and weight in
        // private fields, DynamicBone_Ver02 its particles and weight too. The reference assemblies are
        // publicized, so direct access compiles but the game's Mono refuses it at run time
        // (FieldAccessException "m_Particles is inaccessible"; Studio 0.1.10-0.1.13 exported no dynamic
        // bone settings at all). Reflection is not subject to that check.
        private const System.Reflection.BindingFlags AnyInstance =
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic;

        private static readonly Dictionary<string, System.Reflection.FieldInfo> fieldCache = new Dictionary<string, System.Reflection.FieldInfo>();

        private static object Field(object o, string field)
        {
            if (o == null)
            {
                return null;
            }
            var type = o.GetType();
            string key = type.FullName + "." + field;
            System.Reflection.FieldInfo f;
            if (!fieldCache.TryGetValue(key, out f))
            {
                for (var t = type; t != null && f == null; t = t.BaseType)
                {
                    f = t.GetField(field, AnyInstance);
                }
                fieldCache[key] = f;
            }
            return f != null ? f.GetValue(o) : null;
        }

        private static T Field<T>(object o, string field, T fallback)
        {
            var v = Field(o, field);
            return v is T ? (T)v : fallback;
        }

        /// <summary>The particles of a DynamicBone / DynamicBone_Ver01 (m_ names) or DynamicBone_Ver02 (plain names).</summary>
        private static List<object> Particles(object component, string listField, string prefix, bool hasInitScale, Func<Transform, string> name)
        {
            var particles = new List<object>();
            var list = Field(component, listField) as System.Collections.IEnumerable;
            if (list == null)
            {
                return particles;
            }
            foreach (var p in list)
            {
                var t = Field<Transform>(p, prefix + "Transform", null);
                particles.Add(Particle(t, Field(p, prefix + "ParentIndex", -1),
                    Field(p, prefix + "Damping", 0f), Field(p, prefix + "Elasticity", 0f), Field(p, prefix + "Stiffness", 0f),
                    Field(p, prefix + "Inert", 0f), Field(p, prefix + "Radius", 0f), Field(p, prefix + "EndOffset", Vector3.zero),
                    Field(p, prefix + "InitLocalPosition", Vector3.zero), Field(p, prefix + "InitLocalRotation", Quaternion.identity),
                    hasInitScale ? Field(p, prefix + "InitLocalScale", Vector3.one) : (t != null ? t.localScale : Vector3.one), name));
            }
            return particles;
        }

        public static JsonObject DynamicBone(DynamicBone d, Func<Transform, string> name)
        {
            return new JsonObject()
                .Set("type", "DynamicBone")
                .Set("component", name(d.transform))
                .Set("root", d.m_Root != null ? name(d.m_Root) : null)
                .Set("enabled", d.enabled && d.gameObject.activeInHierarchy)
                .Set("weight", Field(d, "m_Weight", 1f))
                .Set("gravity", V(d.m_Gravity))
                .Set("force", V(d.m_Force))
                .Set("end_length", d.m_EndLength)
                .Set("end_offset", V(d.m_EndOffset))
                .Set("freeze_axis", d.m_FreezeAxis.ToString().ToLowerInvariant())
                .Set("colliders", Colliders(d.m_Colliders, name))
                .Set("particles", Particles(d, "m_Particles", "m_", false, name));
        }

        public static JsonObject DynamicBone(DynamicBone_Ver01 d, Func<Transform, string> name)
        {
            return new JsonObject()
                .Set("type", "DynamicBone_Ver01")
                .Set("component", name(d.transform))
                .Set("root", d.m_Root != null ? name(d.m_Root) : null)
                .Set("enabled", d.enabled && d.gameObject.activeInHierarchy)
                .Set("weight", Field(d, "m_Weight", 1f))
                .Set("gravity", V(d.m_Gravity))
                .Set("force", V(d.m_Force))
                .Set("end_length", d.m_EndLength)
                .Set("end_offset", V(d.m_EndOffset))
                .Set("freeze_axis", "none")
                .Set("colliders", Colliders(d.m_Colliders, name))
                .Set("particles", Particles(d, "m_Particles", "m_", false, name));
        }

        public static JsonObject DynamicBone(DynamicBone_Ver02 d, Func<Transform, string> name)
        {
            return new JsonObject()
                .Set("type", "DynamicBone_Ver02")
                .Set("component", name(d.transform))
                .Set("root", d.Root != null ? name(d.Root) : null)
                .Set("enabled", d.enabled && d.gameObject.activeInHierarchy)
                .Set("weight", Field(d, "Weight", 1f))
                .Set("gravity", V(d.Gravity))
                .Set("force", V(d.Force))
                .Set("end_length", 0f)
                .Set("end_offset", V(Vector3.zero))
                .Set("freeze_axis", "none")
                .Set("pattern", d.PtnNo)
                .Set("colliders", Colliders(d.Colliders, name))
                .Set("particles", Particles(d, "Particles", "", true, name));
        }

        /// <summary>
        /// Every dynamic bone component below a transform, keyed "&lt;prefix&gt;&lt;component path&gt;[#n]"; components
        /// whose key <paramref name="known"/> already has are skipped without being read again.
        /// </summary>
        public static void DynamicBones(Transform root, Func<Transform, string> name, JsonObject into, string prefix, Func<string, bool> known = null)
        {
            var seen = new Dictionary<string, int>();
            Func<Transform, string> key = t =>
            {
                string path = name(t);
                int n;
                seen.TryGetValue(path, out n);
                seen[path] = n + 1;
                return prefix + path + (n > 0 ? "#" + (n + 1) : "");
            };
            foreach (var d in root.GetComponentsInChildren<DynamicBone>(true))
            {
                string k = key(d.transform);
                if (known == null || !known(k))
                {
                    Read(into, k, () => DynamicBone(d, name));
                }
            }
            foreach (var d in root.GetComponentsInChildren<DynamicBone_Ver01>(true))
            {
                string k = key(d.transform);
                if (known == null || !known(k))
                {
                    Read(into, k, () => DynamicBone(d, name));
                }
            }
            foreach (var d in root.GetComponentsInChildren<DynamicBone_Ver02>(true))
            {
                string k = key(d.transform);
                if (known == null || !known(k))
                {
                    Read(into, k, () => DynamicBone(d, name));
                }
            }
        }

        /// <summary>One component's settings; a component that can't be read is logged once and left out,
        /// so the others are still exported.</summary>
        private static void Read(JsonObject into, string key, Func<JsonObject> read)
        {
            try
            {
                into.Set(key, read());
            }
            catch (Exception e)
            {
                into.Set(key, null);
                Plugin.Log.LogWarning("Dynamic bone settings of " + key + " couldn't be read: " + e.Message);
            }
        }

        // ---- Particle systems ----------------------------------------------------------------------

        private static JsonObject Curve(ParticleSystem.MinMaxCurve c)
        {
            var o = new JsonObject().Set("mode", c.mode.ToString().ToLowerInvariant());
            switch (c.mode)
            {
                case ParticleSystemCurveMode.Constant:
                    o.Set("value", c.constant);
                    break;
                case ParticleSystemCurveMode.TwoConstants:
                    o.Set("min", c.constantMin).Set("max", c.constantMax);
                    break;
                default:
                    o.Set("multiplier", c.curveMultiplier);
                    o.Set("curve", Keys(c.mode == ParticleSystemCurveMode.TwoCurves ? c.curveMax : c.curve));
                    if (c.mode == ParticleSystemCurveMode.TwoCurves)
                    {
                        o.Set("curve_min", Keys(c.curveMin));
                    }
                    break;
            }
            return o;
        }

        private static List<object> Keys(AnimationCurve curve)
        {
            var list = new List<object>();
            if (curve != null)
            {
                foreach (var k in curve.keys)
                {
                    list.Add(new object[] { k.time, k.value });
                }
            }
            return list;
        }

        private static object Color(Color c)
        {
            return new object[] { c.r, c.g, c.b, c.a };
        }

        private static JsonObject Gradient(Gradient g)
        {
            if (g == null)
            {
                return null;
            }
            var colors = new List<object>();
            foreach (var k in g.colorKeys)
            {
                colors.Add(new object[] { k.time, k.color.r, k.color.g, k.color.b });
            }
            var alphas = new List<object>();
            foreach (var k in g.alphaKeys)
            {
                alphas.Add(new object[] { k.time, k.alpha });
            }
            return new JsonObject().Set("colors", colors).Set("alphas", alphas);
        }

        private static JsonObject Colors(ParticleSystem.MinMaxGradient g)
        {
            var o = new JsonObject().Set("mode", g.mode.ToString().ToLowerInvariant());
            switch (g.mode)
            {
                case ParticleSystemGradientMode.Color:
                    o.Set("color", Color(g.color));
                    break;
                case ParticleSystemGradientMode.TwoColors:
                    o.Set("min", Color(g.colorMin)).Set("max", Color(g.colorMax));
                    break;
                case ParticleSystemGradientMode.TwoGradients:
                    o.Set("gradient", Gradient(g.gradientMax)).Set("gradient_min", Gradient(g.gradientMin));
                    break;
                default:
                    o.Set("gradient", Gradient(g.gradient));
                    break;
            }
            return o;
        }

        public static JsonObject Particles(ParticleSystem ps, Func<Transform, string> name)
        {
            var main = ps.main;
            var emission = ps.emission;
            var shape = ps.shape;
            var col = ps.colorOverLifetime;
            var size = ps.sizeOverLifetime;
            var vel = ps.velocityOverLifetime;
            var bursts = new ParticleSystem.Burst[emission.burstCount];
            emission.GetBursts(bursts);
            var burstList = new List<object>();
            foreach (var b in bursts)
            {
                burstList.Add(new JsonObject().Set("time", b.time).Set("min", b.minCount).Set("max", b.maxCount)
                    .Set("cycles", b.cycleCount).Set("interval", b.repeatInterval));
            }
            var o = new JsonObject()
                .Set("transform", name(ps.transform))
                .Set("name", ps.name)
                .Set("duration", main.duration)
                .Set("loop", main.loop)
                .Set("prewarm", main.prewarm)
                .Set("start_delay", Curve(main.startDelay))
                .Set("start_lifetime", Curve(main.startLifetime))
                .Set("start_speed", Curve(main.startSpeed))
                .Set("start_size", Curve(main.startSize))
                .Set("start_rotation", Curve(main.startRotation))
                .Set("start_color", Colors(main.startColor))
                .Set("gravity_modifier", Curve(main.gravityModifier))
                .Set("simulation_space", main.simulationSpace.ToString().ToLowerInvariant())
                .Set("simulation_speed", main.simulationSpeed)
                .Set("scaling_mode", main.scalingMode.ToString().ToLowerInvariant())
                .Set("max_particles", main.maxParticles)
                .Set("emission", new JsonObject()
                    .Set("enabled", emission.enabled)
                    .Set("rate_over_time", Curve(emission.rateOverTime))
                    .Set("rate_over_distance", Curve(emission.rateOverDistance))
                    .Set("bursts", burstList))
                .Set("shape", new JsonObject()
                    .Set("enabled", shape.enabled)
                    .Set("type", shape.shapeType.ToString().ToLowerInvariant())
                    .Set("radius", shape.radius)
                    .Set("angle", shape.angle)
                    .Set("arc", shape.arc)
                    .Set("box", V(shape.box))
                    .Set("length", shape.length)
                    .Set("random_direction", shape.randomDirectionAmount))
                .Set("color_over_lifetime", col.enabled ? Colors(col.color) : null)
                .Set("size_over_lifetime", size.enabled ? Curve(size.size) : null)
                .Set("velocity_over_lifetime", vel.enabled ? new JsonObject()
                    .Set("x", Curve(vel.x)).Set("y", Curve(vel.y)).Set("z", Curve(vel.z))
                    .Set("space", vel.space.ToString().ToLowerInvariant()) : null);
            var r = ps.GetComponent<ParticleSystemRenderer>();
            if (r != null)
            {
                var mat = r.sharedMaterial;
                var rend = new JsonObject()
                    .Set("enabled", r.enabled)
                    .Set("render_mode", r.renderMode.ToString().ToLowerInvariant())
                    .Set("material", mat != null ? mat.name : null)
                    .Set("shader", mat != null && mat.shader != null ? mat.shader.name : null);
                if (mat != null)
                {
                    if (mat.HasProperty("_MainTex") && mat.mainTexture != null)
                    {
                        rend.Set("texture", mat.mainTexture.name);
                    }
                    foreach (var p in new[] { "_TintColor", "_Color" })
                    {
                        if (mat.HasProperty(p))
                        {
                            rend.Set("color", Color(mat.GetColor(p)));
                            rend.Set("color_property", p);
                            break;
                        }
                    }
                    string shader = mat.shader != null ? mat.shader.name.ToLowerInvariant() : "";
                    rend.Set("blend", shader.Contains("additive") || shader.Contains("add") ? "add" : "alpha");
                }
                o.Set("renderer", rend);
            }
            return o;
        }
    }
}
