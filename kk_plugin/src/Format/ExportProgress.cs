using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace KK2Blender.Format
{
    /// <summary>
    /// progress.json of an export that is being written (docs/bake-format.md, "Resuming"): what the
    /// export is of (a key: the scene, its length and the settings), how far the bake got (finished
    /// segments), and the state the bake needs to continue the same way (what props and map parts were
    /// written, the outfits worn, the audio, effects and lights seen so far). Unity-free, so it is tested.
    /// </summary>
    public sealed class ExportProgress
    {
        public const string FileName = "progress.json";
        public const string Format = "kk2blender-progress";
        public const int Version = 1;

        public Dictionary<string, object> Data { get; private set; }

        public ExportProgress()
        {
            Data = new Dictionary<string, object>(StringComparer.Ordinal);
            Data["format"] = Format;
            Data["version"] = (double)Version;
            Data["complete"] = false;
            Data["segments_done"] = 0.0;
        }

        private ExportProgress(Dictionary<string, object> data)
        {
            Data = data;
        }

        public string KeyHash
        {
            get { return Data.ContainsKey("key_hash") ? Data["key_hash"] as string : null; }
            set { Data["key_hash"] = value; }
        }

        public bool Complete
        {
            get { return Data.ContainsKey("complete") && Data["complete"] is bool && (bool)Data["complete"]; }
            set { Data["complete"] = value; }
        }

        public int SegmentsDone
        {
            get { return Data.ContainsKey("segments_done") ? Convert.ToInt32(Data["segments_done"], CultureInfo.InvariantCulture) : 0; }
            set { Data["segments_done"] = (double)value; }
        }

        public object this[string key]
        {
            get { object v; return Data.TryGetValue(key, out v) ? v : null; }
            set { Data[key] = value; }
        }

        public bool Has(string key)
        {
            return Data.ContainsKey(key) && Data[key] != null;
        }

        public static ExportProgress Load(string path)
        {
            var data = JsonReader.Parse(File.ReadAllText(path, Encoding.UTF8)) as Dictionary<string, object>;
            if (data == null || !(data.ContainsKey("format") && Format.Equals(data["format"])))
            {
                throw new InvalidDataException(path + " is not a KK2Blender progress file.");
            }
            return new ExportProgress(data);
        }

        /// <summary>Writes the file through a temporary one, so a crash never leaves half of it.</summary>
        public void Save(string path)
        {
            string part = path + ".part";
            File.WriteAllText(part, JsonWriter.Write(Data), new UTF8Encoding(false));
            if (File.Exists(path))
            {
                File.Delete(path);
            }
            File.Move(part, path);
        }

        /// <summary>A stable 64-bit FNV-1a hash of the key's JSON (keys sorted), as 16 hex digits.</summary>
        public static string Hash(IDictionary key)
        {
            string text = JsonWriter.Write(Sorted(key), false);
            ulong h = 14695981039346656037UL;
            foreach (byte b in Encoding.UTF8.GetBytes(text))
            {
                h ^= b;
                h *= 1099511628211UL;
            }
            return h.ToString("x16", CultureInfo.InvariantCulture);
        }

        private static object Sorted(object value)
        {
            var dict = value as IDictionary;
            if (dict != null)
            {
                var keys = new List<string>();
                foreach (var k in dict.Keys)
                {
                    keys.Add((string)k);
                }
                keys.Sort(StringComparer.Ordinal);
                var o = new JsonObject();
                foreach (var k in keys)
                {
                    o.Set(k, Sorted(dict[k]));
                }
                return o;
            }
            if (value is string || value == null)
            {
                return value;
            }
            var list = value as IEnumerable;
            if (list != null)
            {
                var l = new List<object>();
                foreach (var v in list)
                {
                    l.Add(Sorted(v));
                }
                return l;
            }
            // Numbers read back from JSON are doubles: write ints and doubles alike.
            if (value is int || value is long || value is float || value is double)
            {
                return Convert.ToDouble(value, CultureInfo.InvariantCulture);
            }
            return value;
        }

        /// <summary>
        /// The newest unfinished export under root ("kk2b_*" folders) whose key hash matches, or null.
        /// Folders whose progress can't be read are skipped.
        /// </summary>
        public static string FindResumable(string root, string keyHash)
        {
            if (string.IsNullOrEmpty(root) || !Directory.Exists(root))
            {
                return null;
            }
            var folders = new List<string>(Directory.GetDirectories(root, "kk2b_*"));
            folders.Sort(StringComparer.Ordinal);
            for (int i = folders.Count - 1; i >= 0; i--)
            {
                string p = Path.Combine(folders[i], FileName);
                if (!File.Exists(p) || File.Exists(Path.Combine(folders[i], "scene.json")))
                {
                    continue;
                }
                try
                {
                    var progress = Load(p);
                    if (!progress.Complete && progress.KeyHash == keyHash)
                    {
                        return folders[i];
                    }
                }
                catch (Exception)
                {
                }
            }
            return null;
        }
    }

    /// <summary>Segment arithmetic and checks for a segmented bake.</summary>
    public static class Segments
    {
        /// <summary>"c00.s000.k2t": subject id and segment index.</summary>
        public static string FileName(string subject, int index)
        {
            return subject + ".s" + index.ToString("000", CultureInfo.InvariantCulture) + ".k2t";
        }

        public static int Count(int frames, int segmentFrames)
        {
            return (frames + segmentFrames - 1) / segmentFrames;
        }

        /// <summary>Frames of segment <paramref name="index"/> (the last one may be shorter).</summary>
        public static int Length(int frames, int segmentFrames, int index)
        {
            return Math.Min(segmentFrames, frames - index * segmentFrames);
        }

        /// <summary>
        /// How many leading segments are really finished: for each index below <paramref name="claimed"/>,
        /// every subject's file exists, is whole (its header was written last) and holds the frames it
        /// should, starting where it should. The first one that isn't stops the count.
        /// </summary>
        public static int Verify(string tracksDir, IList<string> subjects, int frames, int segmentFrames, int claimed, List<string> notes)
        {
            int total = Count(frames, segmentFrames);
            int done = 0;
            for (int i = 0; i < Math.Min(claimed, total); i++)
            {
                foreach (var s in subjects)
                {
                    string path = Path.Combine(tracksDir, FileName(s, i));
                    string problem = null;
                    if (!File.Exists(path))
                    {
                        problem = "missing";
                    }
                    else
                    {
                        try
                        {
                            var r = TrackReader.ReadHeader(path);
                            var seg = r.Header.ContainsKey("segment") ? r.Header["segment"] as Dictionary<string, object> : null;
                            if (r.FrameCount != Length(frames, segmentFrames, i) || seg == null
                                || Convert.ToInt32(seg["first_frame"], CultureInfo.InvariantCulture) != i * segmentFrames)
                            {
                                problem = "has the wrong frames";
                            }
                        }
                        catch (Exception e)
                        {
                            problem = "is unreadable (" + e.Message + ")";
                        }
                    }
                    if (problem != null)
                    {
                        if (notes != null)
                        {
                            notes.Add(FileName(s, i) + " " + problem + "; recording again from segment " + i);
                        }
                        return done;
                    }
                }
                done = i + 1;
            }
            return done;
        }

        /// <summary>Where a resumed bake starts playing: <paramref name="preRoll"/> frames before the first
        /// unfinished frame (not before 0); those frames run the physics but aren't recorded.</summary>
        public static int PreRollStart(int resumeFrame, int preRoll)
        {
            return Math.Max(0, resumeFrame - Math.Max(0, preRoll));
        }

        /// <summary>Bytes the rest of the bake will need: the average of the segments written so far
        /// times the segments left, plus a quarter for safety (hair and cloth move more in some parts).</summary>
        public static long EstimateRemaining(long bytesWritten, int segmentsWritten, int segmentsLeft)
        {
            if (segmentsWritten <= 0 || segmentsLeft <= 0)
            {
                return 0;
            }
            double perSegment = (double)bytesWritten / segmentsWritten;
            return (long)Math.Ceiling(perSegment * segmentsLeft * 1.25);
        }

        /// <summary>A size for people: "1.4 GB", "820 MB".</summary>
        public static string Size(long bytes)
        {
            if (bytes >= 1L << 30)
            {
                return (bytes / (double)(1L << 30)).ToString("0.0", CultureInfo.InvariantCulture) + " GB";
            }
            return Math.Max(0, bytes / (1L << 20)).ToString(CultureInfo.InvariantCulture) + " MB";
        }
    }

    /// <summary>
    /// Ids handed out in discovery order (audio sources, lights, clips, LUTs) that a resumed bake must
    /// give again to the same things: seeded with each earlier id's stable key, it returns that id the
    /// first time the key is seen again, and new ids after the highest.
    /// </summary>
    public sealed class StableIds
    {
        private readonly Dictionary<string, Queue<int>> seeded = new Dictionary<string, Queue<int>>(StringComparer.Ordinal);
        private readonly HashSet<int> claimed = new HashSet<int>();
        private readonly List<int> seededIds = new List<int>();

        public int Next { get; private set; }

        public void Seed(string key, int id)
        {
            Queue<int> q;
            if (!seeded.TryGetValue(key ?? "", out q))
            {
                q = new Queue<int>();
                seeded[key ?? ""] = q;
            }
            q.Enqueue(id);
            seededIds.Add(id);
            Next = Math.Max(Next, id + 1);
        }

        /// <summary>The id for something with this key: a seeded one not given out yet, else a new one.</summary>
        public int Take(string key)
        {
            Queue<int> q;
            if (seeded.TryGetValue(key ?? "", out q) && q.Count > 0)
            {
                int id = q.Dequeue();
                claimed.Add(id);
                return id;
            }
            int n = Next;
            Next = n + 1;
            claimed.Add(n);
            return n;
        }

        /// <summary>A seeded id for this key not given out yet, if there is one.</summary>
        public bool TryTakeSeeded(string key, out int id)
        {
            Queue<int> q;
            if (seeded.TryGetValue(key ?? "", out q) && q.Count > 0)
            {
                id = q.Dequeue();
                claimed.Add(id);
                return true;
            }
            id = -1;
            return false;
        }

        /// <summary>Seeded ids nothing has claimed (yet).</summary>
        public List<int> Unclaimed()
        {
            var list = new List<int>();
            foreach (var id in seededIds)
            {
                if (!claimed.Contains(id))
                {
                    list.Add(id);
                }
            }
            return list;
        }
    }
}
