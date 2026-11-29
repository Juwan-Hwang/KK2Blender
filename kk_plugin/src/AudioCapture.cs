using System;
using System.Collections.Generic;
using System.IO;
using KK2Blender.Format;
using UnityEngine;

namespace KK2Blender
{
    /// <summary>
    /// What the scene plays, per frame: every AudioSource in the scene (Studio's BGM, environment sound
    /// and outside audio, character voices, anything Timeline or a plugin plays), so nothing has to know
    /// which system started it. Channel "audio:&lt;n&gt;" per source: playing, clip (index in audio clips),
    /// clip time (seconds), volume, pitch, loop, mute, spatial blend, gain at the listener (volume with
    /// Unity's distance roll-off for 3D sources). Each clip is written once as audio/clip_NNN.wav from its
    /// samples (AudioClip.GetData); a clip whose samples can't be read (streamed or compressed in memory)
    /// is copied from Studio's UserData/audio when it is the outside-audio file, else noted.
    ///
    /// Audio plays in real time while the bake runs slower, so the clip time read here runs ahead of the
    /// bake; the add-on uses only when a clip starts, stops, restarts or changes, and lays the clip at
    /// real speed from there, which is how it sounds when the scene plays in Studio.
    /// </summary>
    internal sealed class AudioCapture
    {
        public const string Layout = "playing,clip,time,volume,pitch,loop,mute,spatial_blend,gain";
        public const int Width = 9;

        private readonly string folder;
        private readonly Dictionary<AudioSource, int> sourceOf = new Dictionary<AudioSource, int>();
        private readonly JsonObject sources = new JsonObject();
        private readonly Dictionary<int, int> clipOf = new Dictionary<int, int>();
        private readonly List<object> clips = new List<object>();
        public readonly List<string> Notes = new List<string>();

        public AudioCapture(string folder)
        {
            this.folder = folder;
        }

        public void Sample(TrackSet tracks)
        {
            AudioListener listener = UnityEngine.Object.FindObjectOfType<AudioListener>();
            foreach (var s in UnityEngine.Object.FindObjectsOfType<AudioSource>())
            {
                int id;
                if (!sourceOf.TryGetValue(s, out id))
                {
                    if (!s.isPlaying)
                    {
                        continue; // only sources that play at some point get a channel
                    }
                    id = sourceOf.Count;
                    sourceOf[s] = id;
                    sources.Add("audio:" + id, new JsonObject()
                        .Set("name", s.name)
                        .Set("path", Space.PathBelow(s.transform, null))
                        .Set("mixer_group", s.outputAudioMixerGroup != null ? s.outputAudioMixerGroup.name : null));
                }
            }
            foreach (var kv in sourceOf)
            {
                var s = kv.Key;
                var r = new float[Width];
                if (s == null)
                {
                    tracks.Put("audio:" + kv.Value, "audio", r);
                    continue;
                }
                bool playing = s.isPlaying && s.clip != null && s.enabled && s.gameObject.activeInHierarchy;
                r[0] = playing ? 1f : 0f;
                r[1] = playing ? Clip(s.clip) : -1f;
                r[2] = playing ? s.time : 0f;
                r[3] = s.volume;
                r[4] = s.pitch;
                r[5] = s.loop ? 1f : 0f;
                r[6] = s.mute ? 1f : 0f;
                r[7] = s.spatialBlend;
                r[8] = Gain(s, listener);
                tracks.Put("audio:" + kv.Value, "audio", r);
            }
        }

        /// <summary>Volume at the listener: Unity's logarithmic roll-off (min/distance) or linear roll-off,
        /// mixed by the spatial blend. Custom roll-off curves are taken as logarithmic.</summary>
        private static float Gain(AudioSource s, AudioListener listener)
        {
            float v = s.mute ? 0f : s.volume;
            if (s.spatialBlend <= 0f || listener == null)
            {
                return v;
            }
            float d = Vector3.Distance(s.transform.position, listener.transform.position);
            float att;
            if (s.rolloffMode == AudioRolloffMode.Linear)
            {
                att = Mathf.Clamp01((s.maxDistance - d) / Mathf.Max(s.maxDistance - s.minDistance, 1e-4f));
            }
            else
            {
                att = d <= s.minDistance ? 1f : Mathf.Clamp01(s.minDistance / d);
                if (d > s.maxDistance)
                {
                    att = Mathf.Clamp01(s.minDistance / s.maxDistance);
                }
            }
            return v * Mathf.Lerp(1f, att, s.spatialBlend);
        }

        private int Clip(AudioClip clip)
        {
            int index;
            if (clipOf.TryGetValue(clip.GetInstanceID(), out index))
            {
                return index;
            }
            index = clips.Count;
            clipOf[clip.GetInstanceID()] = index;
            string file = "audio/clip_" + index.ToString("000") + ".wav";
            var entry = new JsonObject().Set("name", clip.name).Set("length", clip.length)
                .Set("frequency", clip.frequency).Set("channels", clip.channels);
            try
            {
                Directory.CreateDirectory(Path.Combine(folder, "audio"));
                var data = new float[clip.samples * clip.channels];
                if (clip.samples > 0 && clip.GetData(data, 0))
                {
                    File.WriteAllBytes(Path.Combine(folder, file), Wav.Encode(data, clip.channels, clip.frequency));
                    entry.Set("file", file).Set("source", "samples");
                }
                else if (!CopyOutsideAudio(clip, index, entry))
                {
                    entry.Set("file", null);
                    Notes.Add("sound " + clip.name + " plays during the clip but its samples can't be read (streamed or compressed); it is left out");
                }
            }
            catch (Exception e)
            {
                entry.Set("file", null);
                Notes.Add("sound " + clip.name + " couldn't be written (" + e.Message + ")");
            }
            clips.Add(entry);
            return index;
        }

        /// <summary>Studio's outside audio is a file in UserData/audio: copied as it is.</summary>
        private bool CopyOutsideAudio(AudioClip clip, int index, JsonObject entry)
        {
            var studio = Singleton<Studio.Studio>.Instance;
            var outside = studio != null && studio.sceneInfo != null ? studio.sceneInfo.outsideSoundCtrl : null;
            if (outside == null || string.IsNullOrEmpty(outside.fileName))
            {
                return false;
            }
            string path = UserData.Path + "audio/" + outside.fileName;
            if (!File.Exists(path) || Path.GetFileNameWithoutExtension(path) != clip.name && !clip.name.Contains(Path.GetFileNameWithoutExtension(path)))
            {
                return false;
            }
            string file = "audio/clip_" + index.ToString("000") + Path.GetExtension(path).ToLowerInvariant();
            File.Copy(path, Path.Combine(folder, file), true);
            entry.Set("file", file).Set("source", "userdata");
            return true;
        }

        public JsonObject Header()
        {
            return sources;
        }

        /// <summary>For scene.json: the clips, Studio's sound settings at export, and the layout.</summary>
        public JsonObject Describe()
        {
            var o = new JsonObject().Set("layout", Layout).Set("clips", clips).Set("sources", sources);
            var studio = Singleton<Studio.Studio>.Instance;
            var si = studio != null ? studio.sceneInfo : null;
            if (si != null)
            {
                o.Set("studio", new JsonObject()
                    .Set("bgm", new JsonObject().Set("play", si.bgmCtrl.play).Set("no", si.bgmCtrl.no).Set("repeat", si.bgmCtrl.repeat.ToString()))
                    .Set("env", new JsonObject().Set("play", si.envCtrl.play).Set("no", si.envCtrl.no).Set("repeat", si.envCtrl.repeat.ToString()))
                    .Set("outside", new JsonObject().Set("play", si.outsideSoundCtrl.play).Set("file", si.outsideSoundCtrl.fileName)
                        .Set("repeat", si.outsideSoundCtrl.repeat.ToString())));
            }
            return o;
        }
    }
}
