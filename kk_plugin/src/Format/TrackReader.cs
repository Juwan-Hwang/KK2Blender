using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace KK2Blender.Format
{
    /// <summary>
    /// Reads track files back: the header (to check a segment of an unfinished export is whole and to
    /// learn its channels before resuming) and, for tests, the decoded records. Formats 1 and 2.
    /// </summary>
    public sealed class TrackReader
    {
        public sealed class ChannelInfo
        {
            public string Name;
            public string Kind;
            public int Width;
            public int Start;
            public int Count;
            public bool Constant;
            public string Encoding;
            public long Offset;
            public long Size;
        }

        private readonly byte[] data;
        private readonly long dataStart;

        public Dictionary<string, object> Header { get; private set; }
        public int FrameCount { get; private set; }
        public int Version { get; private set; }
        public List<ChannelInfo> Channels { get; private set; }

        private TrackReader(byte[] data, long fileLength, long dataStart, Dictionary<string, object> header, int version)
        {
            this.data = data;
            this.dataStart = dataStart;
            Header = header;
            Version = version;
            FrameCount = Convert.ToInt32(header["frame_count"]);
            Channels = new List<ChannelInfo>();
            foreach (var o in (List<object>)header["channels"])
            {
                var c = (Dictionary<string, object>)o;
                var info = new ChannelInfo
                {
                    Name = (string)c["name"],
                    Kind = (string)c["kind"],
                    Width = Convert.ToInt32(c["width"]),
                    Start = Convert.ToInt32(c["start"]),
                    Count = Convert.ToInt32(c["count"]),
                    Constant = (bool)c["constant"],
                    Encoding = c.ContainsKey("encoding") ? (string)c["encoding"] : "raw",
                    Offset = Convert.ToInt64(c["offset"]),
                };
                long rawSize = (info.Constant ? 1L : info.Count) * info.Width * 4L;
                info.Size = c.ContainsKey("size") ? Convert.ToInt64(c["size"]) : rawSize;
                if (info.Encoding == "raw" && info.Size != rawSize)
                {
                    throw new InvalidDataException("Channel " + info.Name + " has the wrong size.");
                }
                if (info.Offset < 0 || dataStart + info.Offset + info.Size > fileLength)
                {
                    throw new InvalidDataException("Channel " + info.Name + " runs past the end of the file.");
                }
                Channels.Add(info);
            }
        }

        /// <summary>Reads and checks a whole file (data and header); throws InvalidDataException when it is cut short or unknown.</summary>
        public static TrackReader Read(string path)
        {
            return Read(File.ReadAllBytes(path));
        }

        public static TrackReader Read(byte[] file)
        {
            if (file.Length < 8)
            {
                throw new InvalidDataException("Not a track file.");
            }
            string magic = System.Text.Encoding.ASCII.GetString(file, 0, 4);
            if (magic == TrackSet.MagicV1)
            {
                int length = BitConverter.ToInt32(file, 4);
                if (length < 0 || 8L + length > file.Length)
                {
                    throw new InvalidDataException("The header runs past the end of the file.");
                }
                var h = Parse(System.Text.Encoding.UTF8.GetString(file, 8, length));
                return new TrackReader(file, file.Length, 8 + length, h, 1);
            }
            if (magic != TrackSet.Magic || file.Length < 16)
            {
                throw new InvalidDataException("Not a track file.");
            }
            long at = BitConverter.ToInt64(file, 8);
            if (at < 16 || at > file.Length)
            {
                throw new InvalidDataException("The track file wasn't finished.");
            }
            var header = Parse(System.Text.Encoding.UTF8.GetString(file, (int)at, file.Length - (int)at));
            return new TrackReader(file, file.Length, 16, header, BitConverter.ToInt32(file, 4));
        }

        /// <summary>
        /// Reads only the header of a file and checks that every channel fits in it, without loading the
        /// data (segments can be large). Bits() isn't available on the result.
        /// </summary>
        public static TrackReader ReadHeader(string path)
        {
            using (var f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                long length = f.Length;
                var head = new byte[16];
                if (length < 8 || f.Read(head, 0, 16) < 8)
                {
                    throw new InvalidDataException("Not a track file.");
                }
                string magic = System.Text.Encoding.ASCII.GetString(head, 0, 4);
                long at;
                long dataStart;
                int version;
                if (magic == TrackSet.MagicV1)
                {
                    int n = BitConverter.ToInt32(head, 4);
                    at = 8;
                    dataStart = 8L + n;
                    version = 1;
                    if (n < 0 || dataStart > length)
                    {
                        throw new InvalidDataException("The header runs past the end of the file.");
                    }
                }
                else if (magic == TrackSet.Magic && length >= 16)
                {
                    at = BitConverter.ToInt64(head, 8);
                    dataStart = 16;
                    version = BitConverter.ToInt32(head, 4);
                    if (at < 16 || at > length)
                    {
                        throw new InvalidDataException("The track file wasn't finished.");
                    }
                }
                else
                {
                    throw new InvalidDataException("Not a track file.");
                }
                long end = version == 1 ? dataStart : length;
                var text = new byte[end - at];
                f.Position = at;
                int done = 0;
                while (done < text.Length)
                {
                    int r = f.Read(text, done, text.Length - done);
                    if (r <= 0)
                    {
                        throw new InvalidDataException("The track file is shorter than its header says.");
                    }
                    done += r;
                }
                return new TrackReader(null, length, dataStart, Parse(System.Text.Encoding.UTF8.GetString(text)), version);
            }
        }

        private static Dictionary<string, object> Parse(string text)
        {
            var h = JsonReader.Parse(text) as Dictionary<string, object>;
            if (h == null || !h.ContainsKey("frame_count") || !h.ContainsKey("channels"))
            {
                throw new InvalidDataException("Unreadable track file header.");
            }
            return h;
        }

        /// <summary>
        /// One header for several segments of a subject: later segments win, and dictionaries (renderers,
        /// materials, lights, …, which grow as the bake sees new things) are merged key by key. The same rule
        /// as the add-on's k2t.merge_headers.
        /// </summary>
        public static Dictionary<string, object> MergeHeaders(IEnumerable<Dictionary<string, object>> headers)
        {
            var output = new Dictionary<string, object>(StringComparer.Ordinal);
            foreach (var h in headers)
            {
                foreach (var kv in h)
                {
                    if (kv.Key == "channels" || kv.Key == "segment" || kv.Key == "frame_count")
                    {
                        continue;
                    }
                    var dict = kv.Value as Dictionary<string, object>;
                    object existing;
                    Dictionary<string, object> before;
                    if (dict != null && output.TryGetValue(kv.Key, out existing) && (before = existing as Dictionary<string, object>) != null)
                    {
                        var merged = new Dictionary<string, object>(before, StringComparer.Ordinal);
                        foreach (var e in dict)
                        {
                            merged[e.Key] = e.Value;
                        }
                        output[kv.Key] = merged;
                    }
                    else
                    {
                        output[kv.Key] = kv.Value;
                    }
                }
            }
            return output;
        }

        public ChannelInfo Find(string name)
        {
            foreach (var c in Channels)
            {
                if (c.Name == name)
                {
                    return c;
                }
            }
            return null;
        }

        /// <summary>The stored records' bits, (count x width) row-major; a constant channel's one record repeated.</summary>
        public int[] Bits(ChannelInfo c)
        {
            if (data == null)
            {
                throw new InvalidOperationException("Only the header was read.");
            }
            var output = new int[c.Count * c.Width];
            long at = dataStart + c.Offset;
            if (c.Constant)
            {
                for (int r = 0; r < c.Count; r++)
                {
                    Buffer.BlockCopy(data, (int)at, output, r * c.Width * 4, c.Width * 4);
                }
                return output;
            }
            if (c.Encoding == "raw")
            {
                Buffer.BlockCopy(data, (int)at, output, 0, output.Length * 4);
                return output;
            }
            if (c.Encoding != "xor4")
            {
                throw new InvalidDataException("Unknown encoding " + c.Encoding);
            }
            var prev = new int[c.Width];
            int done = 0;
            while (done < c.Count)
            {
                int n = BitConverter.ToInt32(data, (int)at);
                int mode = BitConverter.ToInt32(data, (int)at + 4);
                at += 8;
                int values = n * c.Width;
                int baseV = done * c.Width;
                if (mode == 0)
                {
                    Buffer.BlockCopy(data, (int)at, output, baseV * 4, values * 4);
                    at += values * 4L;
                }
                else
                {
                    var lengths = new int[4];
                    for (int p = 0; p < 4; p++)
                    {
                        lengths[p] = BitConverter.ToInt32(data, (int)at + 4 * p);
                    }
                    at += 16;
                    int bitmapLength = (values + 7) / 8;
                    var x = new uint[values];
                    for (int p = 0; p < 4; p++)
                    {
                        long bitmap = at;
                        long bytes = at + bitmapLength;
                        int k = 0;
                        for (int v = 0; v < values; v++)
                        {
                            if ((data[bitmap + (v >> 3)] & (1 << (v & 7))) != 0)
                            {
                                x[v] |= (uint)data[bytes + k++] << (8 * p);
                            }
                        }
                        at = bytes + lengths[p];
                    }
                    for (int r = 0; r < n; r++)
                    {
                        for (int col = 0; col < c.Width; col++)
                        {
                            int b = (int)x[r * c.Width + col] ^ prev[col];
                            prev[col] = b;
                            output[baseV + r * c.Width + col] = b;
                        }
                    }
                    done += n;
                    continue;
                }
                for (int col = 0; col < c.Width; col++)
                {
                    prev[col] = output[baseV + (n - 1) * c.Width + col];
                }
                done += n;
            }
            return output;
        }
    }
}
