using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace KK2Blender.Format
{
    /// <summary>
    /// A set of per-frame channels, written to ".k2t" track files (see docs/bake-format.md).
    ///
    /// A channel is a named stream of fixed-width float32 records, one per frame, from the frame it
    /// first appeared on. Frames where the source didn't exist (an outfit object that was destroyed
    /// and rebuilt) hold NaN.
    ///
    /// Everything stored is lossless: a channel whose records are all bit-identical is kept once
    /// ("constant", found while recording, so it never fills memory or the scratch file), and the
    /// rest are written either as plain float32 or "xor4": each record XORed with the one before
    /// (bit patterns, not arithmetic) and the four byte planes stored without their zero bytes. The
    /// reader restores the exact bits.
    ///
    /// A long bake can be written in segments (<see cref="SaveSegment"/>): each segment is a complete
    /// track file for its frames, and the add-on joins them.
    /// </summary>
    public sealed class TrackSet
    {
        public const string Magic = "K2T2";
        public const string MagicV1 = "K2T1";
        public const int Version = 2;

        /// <summary>The bits of float.NaN as .NET writes it: what padding records hold.</summary>
        public const int PadBits = unchecked((int)0xFFC00000);

        private readonly Dictionary<string, Channel> byName = new Dictionary<string, Channel>();
        private readonly List<Channel> order = new List<Channel>();
        private readonly Dictionary<string, int> knownWidths = new Dictionary<string, int>();
        private SpillStore spill;
        private bool started;

        /// <summary>Write changing channels as xor4 (default) or as plain float32.</summary>
        public bool Encode = true;

        /// <summary>One past the last frame begun (absolute frame numbers).</summary>
        public int FrameCount { get; private set; }

        /// <summary>The first frame of the records held now (0, or where the current segment began).</summary>
        public int SegmentStart { get; private set; }

        public IList<Channel> Channels { get { return order; } }

        /// <summary>
        /// Keeps the recorded data in a scratch file in this folder instead of in memory, so long clips with
        /// many characters or animated props don't run Studio out of memory. Each channel holds at most one
        /// small block in memory. Set before the first frame; the file is deleted on Save or Dispose, and
        /// emptied after each segment.
        /// </summary>
        public void SpillTo(string folder)
        {
            if (order.Count > 0)
            {
                throw new InvalidOperationException("SpillTo must be called before any channel is recorded.");
            }
            spill = new SpillStore(folder);
        }

        /// <summary>Starts recording at an absolute frame other than 0 (a resumed export). Before the first frame.</summary>
        public void StartAt(int frame)
        {
            if (started || frame < 0)
            {
                throw new InvalidOperationException("StartAt must be called once, before the first frame.");
            }
            FrameCount = frame;
            SegmentStart = frame;
        }

        /// <summary>
        /// A channel an earlier segment (of a resumed export) already had: later channels of that name must
        /// have the same width, and <see cref="WidthOf"/> reports it, so names are chosen the same way.
        /// </summary>
        public void Know(string name, int width)
        {
            if (!byName.ContainsKey(name))
            {
                knownWidths[name] = width;
            }
        }

        /// <summary>The width of a channel of this name, recorded now or in an earlier segment.</summary>
        public bool WidthOf(string name, out int width)
        {
            Channel ch;
            if (byName.TryGetValue(name, out ch))
            {
                width = ch.Width;
                return true;
            }
            return knownWidths.TryGetValue(name, out width);
        }

        /// <summary>Starts frame <paramref name="frame"/>. Frames must be begun in order.</summary>
        public void BeginFrame(int frame)
        {
            if (frame != FrameCount)
            {
                throw new InvalidOperationException("Frames must be recorded in order: expected " + FrameCount + ", got " + frame + ".");
            }
            started = true;
            FrameCount = frame + 1;
        }

        /// <summary>The channel with this name, created on first use with the given kind and width.</summary>
        public Channel Get(string name, string kind, int width)
        {
            Channel ch;
            if (byName.TryGetValue(name, out ch))
            {
                if (ch.Width != width)
                {
                    throw new InvalidOperationException("Channel '" + name + "' was created with width " + ch.Width + ", not " + width + ".");
                }
                return ch;
            }
            int known;
            if (knownWidths.TryGetValue(name, out known) && known != width)
            {
                throw new InvalidOperationException("Channel '" + name + "' had width " + known + " in an earlier segment, not " + width + ".");
            }
            ch = new Channel(name, kind, width, Math.Max(SegmentStart, FrameCount - 1), spill);
            byName.Add(name, ch);
            order.Add(ch);
            return ch;
        }

        public bool TryGet(string name, out Channel channel)
        {
            return byName.TryGetValue(name, out channel);
        }

        /// <summary>Writes the record of the current frame.</summary>
        public void Put(string name, string kind, float[] record)
        {
            Get(name, kind, record.Length).Put(FrameCount - 1, record);
        }

        public void Put(string name, string kind, float value)
        {
            Get(name, kind, 1).Put(FrameCount - 1, value);
        }

        /// <summary>
        /// Writes the whole recording as one track file (format 2, see docs/bake-format.md): magic,
        /// u32 version, u64 header offset, the channels' data, then the UTF-8 JSON header.
        /// </summary>
        public void Save(Stream stream, JsonObject extraHeader = null)
        {
            Write(stream, extraHeader, null, false);
        }

        public void Save(string path, JsonObject extraHeader = null)
        {
            WriteAtomically(path, s => Save(s, extraHeader));
            Dispose();
        }

        /// <summary>
        /// Writes the frames since the last segment (or since the start) as a complete track file, then
        /// forgets them, keeping the channels (names, widths) for the next segment. A channel nobody wrote
        /// in this segment is left out of its file; the reader fills those frames with padding.
        /// </summary>
        public void SaveSegment(Stream stream, JsonObject extraHeader, int index)
        {
            var info = new JsonObject()
                .Set("index", index)
                .Set("first_frame", SegmentStart)
                .Set("frames", FrameCount - SegmentStart);
            Write(stream, extraHeader, info, true);
            foreach (var ch in order)
            {
                ch.Reset(FrameCount);
            }
            if (spill != null)
            {
                spill.Clear();
            }
            SegmentStart = FrameCount;
        }

        public void SaveSegment(string path, JsonObject extraHeader, int index)
        {
            WriteAtomically(path, s => SaveSegment(s, extraHeader, index));
        }

        /// <summary>Writes to "path.part" and renames it, so a file at path is always complete.</summary>
        private static void WriteAtomically(string path, Action<Stream> write)
        {
            string part = path + ".part";
            using (var f = new FileStream(part, FileMode.Create, FileAccess.ReadWrite, FileShare.None, 1 << 16))
            {
                write(f);
            }
            if (File.Exists(path))
            {
                File.Delete(path);
            }
            File.Move(part, path);
        }

        private void Write(Stream stream, JsonObject extraHeader, JsonObject segment, bool skipUnwritten)
        {
            if (!BitConverter.IsLittleEndian)
            {
                throw new NotSupportedException("Big-endian hosts are not supported.");
            }
            if (!stream.CanSeek)
            {
                throw new NotSupportedException("Track files are written to seekable streams.");
            }
            long origin = stream.Position;
            var w = new BinaryWriter(stream);
            w.Write(Encoding.ASCII.GetBytes(Magic));
            w.Write((uint)Version);
            w.Write((ulong)0); // header offset, filled in last: a file cut short has 0 here
            w.Flush();
            long dataStart = stream.Position;

            var channels = new List<object>();
            var encoder = new ChunkEncoder();
            foreach (var ch in order)
            {
                if (skipUnwritten && !ch.WrittenInSegment)
                {
                    continue;
                }
                ch.PadTo(FrameCount);
                long offset = stream.Position - dataStart;
                string encoding;
                bool constant = ch.IsConstant();
                if (constant)
                {
                    encoding = "raw";
                    ch.WriteRaw(stream, 1);
                }
                else if (Encode)
                {
                    encoding = "xor4";
                    ch.WriteXor4(stream, encoder);
                }
                else
                {
                    encoding = "raw";
                    ch.WriteRaw(stream, ch.Count);
                }
                long size = stream.Position - dataStart - offset;
                int pad = (int)((4 - (size % 4)) % 4);
                for (int i = 0; i < pad; i++)
                {
                    stream.WriteByte(0);
                }
                channels.Add(new JsonObject()
                    .Set("name", ch.Name)
                    .Set("kind", ch.Kind)
                    .Set("width", ch.Width)
                    .Set("start", ch.First - SegmentStart)
                    .Set("count", ch.Count)
                    .Set("constant", constant)
                    .Set("encoding", encoding)
                    .Set("offset", offset)
                    .Set("size", size));
            }

            var header = extraHeader ?? new JsonObject();
            header.Set("k2t_version", Version);
            header.Set("frame_count", FrameCount - SegmentStart);
            if (segment != null)
            {
                header.Set("segment", segment);
            }
            header.Set("channels", channels);
            long headerAt = stream.Position - origin;
            byte[] headerBytes = Encoding.UTF8.GetBytes(JsonWriter.Write(header, false));
            stream.Write(headerBytes, 0, headerBytes.Length);
            long end = stream.Position;
            stream.Position = origin + 8;
            w.Write((ulong)headerAt);
            w.Flush();
            stream.Position = end;
            stream.Flush();
        }

        /// <summary>Deletes the scratch file, if any.</summary>
        public void Dispose()
        {
            if (spill != null)
            {
                spill.Dispose();
            }
        }
    }

    /// <summary>Float and int views of the same 4 bytes, to compare and XOR floats by their bits.</summary>
    [StructLayout(LayoutKind.Explicit)]
    internal struct FloatBits
    {
        [FieldOffset(0)] public float F;
        [FieldOffset(0)] public int I;

        public static int Of(float f)
        {
            var b = new FloatBits();
            b.F = f;
            return b.I;
        }
    }

    /// <summary>
    /// The xor4 encoding of a run of records (docs/bake-format.md). One chunk:
    /// u32 records, u32 mode; mode 0: the records as float32; mode 1: u32 byte count of each of the 4
    /// planes, then per plane (low byte first) a bitmap of its nonzero bytes (bit v of byte v/8 for value
    /// v, records times components in record order) followed by those bytes. A value is the float's bits
    /// XOR the same component of the record before (0 before the channel's first record in the file).
    /// Mode 0 is used when it is smaller.
    /// </summary>
    internal sealed class ChunkEncoder
    {
        private byte[][] bitmaps = new byte[4][];
        private byte[][] planes = new byte[4][];
        private readonly int[] lengths = new int[4];
        private int[] bits = new int[0];
        private byte[] bytes = new byte[0];

        /// <summary>Encodes records [0, n) of data (width w); prev holds the bits of the record before and is updated.</summary>
        public void Write(Stream s, float[] data, int n, int w, int[] prev)
        {
            int values = n * w;
            if (bits.Length < values)
            {
                bits = new int[values];
            }
            Buffer.BlockCopy(data, 0, bits, 0, values * 4);
            int bitmapLength = (values + 7) / 8;
            for (int p = 0; p < 4; p++)
            {
                if (bitmaps[p] == null || bitmaps[p].Length < bitmapLength)
                {
                    bitmaps[p] = new byte[bitmapLength];
                    planes[p] = new byte[values];
                }
                else
                {
                    Array.Clear(bitmaps[p], 0, bitmapLength);
                }
                lengths[p] = 0;
            }
            int v = 0;
            for (int r = 0; r < n; r++)
            {
                for (int c = 0; c < w; c++, v++)
                {
                    int b = bits[v];
                    uint x = (uint)(b ^ prev[c]);
                    prev[c] = b;
                    if (x == 0)
                    {
                        continue;
                    }
                    for (int p = 0; p < 4; p++)
                    {
                        byte by = (byte)(x >> (8 * p));
                        if (by != 0)
                        {
                            bitmaps[p][v >> 3] |= (byte)(1 << (v & 7));
                            planes[p][lengths[p]++] = by;
                        }
                    }
                }
            }
            long encoded = 16 + 4L * bitmapLength + lengths[0] + lengths[1] + lengths[2] + lengths[3];
            long raw = 4L * values;
            var w32 = new byte[4];
            WriteU32(s, w32, (uint)n);
            if (raw <= encoded)
            {
                WriteU32(s, w32, 0);
                if (bytes.Length < values * 4)
                {
                    bytes = new byte[values * 4];
                }
                Buffer.BlockCopy(data, 0, bytes, 0, values * 4);
                s.Write(bytes, 0, values * 4);
                return;
            }
            WriteU32(s, w32, 1);
            for (int p = 0; p < 4; p++)
            {
                WriteU32(s, w32, (uint)lengths[p]);
            }
            for (int p = 0; p < 4; p++)
            {
                s.Write(bitmaps[p], 0, bitmapLength);
                s.Write(planes[p], 0, lengths[p]);
            }
        }

        private static void WriteU32(Stream s, byte[] buf, uint value)
        {
            buf[0] = (byte)value;
            buf[1] = (byte)(value >> 8);
            buf[2] = (byte)(value >> 16);
            buf[3] = (byte)(value >> 24);
            s.Write(buf, 0, 4);
        }
    }

    /// <summary>One scratch file that channels append full blocks to.</summary>
    internal sealed class SpillStore : IDisposable
    {
        private readonly string path;
        private FileStream file;
        private byte[] bytes = new byte[0];

        public SpillStore(string folder)
        {
            Directory.CreateDirectory(folder);
            path = Path.Combine(folder, Guid.NewGuid().ToString("N") + ".spill");
            file = new FileStream(path, FileMode.Create, FileAccess.ReadWrite, FileShare.None, 1 << 16);
        }

        /// <summary>Appends floats [0, count) and returns where they went.</summary>
        public long Append(float[] data, int count)
        {
            long at = file.Length;
            file.Seek(at, SeekOrigin.Begin);
            int n = count * 4;
            if (bytes.Length < n)
            {
                bytes = new byte[n];
            }
            Buffer.BlockCopy(data, 0, bytes, 0, n);
            file.Write(bytes, 0, n);
            return at;
        }

        /// <summary>Reads count floats at a position into data.</summary>
        public void Read(long at, float[] data, int count)
        {
            int n = count * 4;
            if (bytes.Length < n)
            {
                bytes = new byte[n];
            }
            file.Seek(at, SeekOrigin.Begin);
            int done = 0;
            while (done < n)
            {
                int r = file.Read(bytes, done, n - done);
                if (r <= 0)
                {
                    throw new EndOfStreamException("Scratch file is shorter than expected.");
                }
                done += r;
            }
            Buffer.BlockCopy(bytes, 0, data, 0, n);
        }

        /// <summary>Empties the file (after a segment is written).</summary>
        public void Clear()
        {
            file.SetLength(0);
        }

        public void Dispose()
        {
            if (file == null)
            {
                return;
            }
            file.Dispose();
            file = null;
            try
            {
                File.Delete(path);
            }
            catch (IOException)
            {
            }
        }
    }

    public sealed class Channel
    {
        // Records are kept in blocks of about 64 KB. Without a spill store every block stays in memory;
        // with one, full blocks go to the scratch file and only the block being filled stays here.
        private const int BlockFloats = 16384;

        // xor4 chunks hold about 1 MB of records, so the reader decodes few of them.
        private const int ChunkFloats = 262144;

        private readonly SpillStore spill;
        private readonly int recordsPerBlock;
        private readonly List<float[]> memBlocks = new List<float[]>();
        private readonly List<long> spilled = new List<long>();
        private float[] current;
        private int currentRecords;

        // While every record so far equals the first (bit for bit), only the first is kept and Count
        // counts the rest; the first different record writes the run out and switches to blocks.
        private float[] first;
        private int[] firstBits;
        private bool constant = true;

        internal Channel(string name, string kind, int width, int start, SpillStore spill)
        {
            if (width <= 0)
            {
                throw new ArgumentOutOfRangeException("width");
            }
            Name = name;
            Kind = kind;
            Width = width;
            Start = Math.Max(0, start);
            First = Start;
            WrittenInSegment = true;
            this.spill = spill;
            recordsPerBlock = Math.Max(1, BlockFloats / width);
        }

        public Channel(string name, string kind, int width, int start) : this(name, kind, width, start, null)
        {
        }

        public string Name { get; private set; }
        public string Kind { get; private set; }
        public int Width { get; private set; }

        /// <summary>The first frame this channel ever had a record for.</summary>
        public int Start { get; private set; }

        /// <summary>The frame of the first record held now (Start, or the current segment's first frame).</summary>
        public int First { get; private set; }

        /// <summary>How many records it holds now, from First.</summary>
        public int Count { get; private set; }

        /// <summary>One past the last frame recorded (absolute).</summary>
        public int End { get { return First + Count; } }

        /// <summary>Created or written since the current segment began.</summary>
        public bool WrittenInSegment { get; private set; }

        private bool SameAsFirst(float[] record, int offset)
        {
            for (int c = 0; c < Width; c++)
            {
                if (FloatBits.Of(record[offset + c]) != firstBits[c])
                {
                    return false;
                }
            }
            return true;
        }

        private void Append(float[] record, int offset)
        {
            if (first == null)
            {
                first = new float[Width];
                firstBits = new int[Width];
                Array.Copy(record, offset, first, 0, Width);
                for (int c = 0; c < Width; c++)
                {
                    firstBits[c] = FloatBits.Of(first[c]);
                }
                Count++;
                return;
            }
            if (constant)
            {
                if (SameAsFirst(record, offset))
                {
                    Count++;
                    return;
                }
                constant = false;
                int run = Count;
                Count = 0;
                for (int i = 0; i < run; i++)
                {
                    Store(first, 0);
                }
            }
            Store(record, offset);
        }

        private void Store(float[] record, int offset)
        {
            if (current == null)
            {
                current = new float[recordsPerBlock * Width];
                currentRecords = 0;
            }
            Array.Copy(record, offset, current, currentRecords * Width, Width);
            currentRecords++;
            Count++;
            if (currentRecords == recordsPerBlock)
            {
                if (spill != null)
                {
                    spilled.Add(spill.Append(current, current.Length));
                }
                else
                {
                    memBlocks.Add(current);
                    current = null;
                }
                currentRecords = 0;
            }
        }

        /// <summary>Forgets the records held (they were written to a segment); the next one is for frame <paramref name="next"/>.</summary>
        internal void Reset(int next)
        {
            memBlocks.Clear();
            spilled.Clear();
            current = null;
            currentRecords = 0;
            first = null;
            firstBits = null;
            constant = true;
            Count = 0;
            First = next;
            WrittenInSegment = false;
        }

        /// <summary>Fills NaN records up to (not including) absolute frame <paramref name="frameEnd"/>.</summary>
        public void PadTo(int frameEnd)
        {
            int records = frameEnd - First;
            if (records <= Count)
            {
                return;
            }
            var nan = new float[Width];
            for (int i = 0; i < Width; i++)
            {
                nan[i] = float.NaN;
            }
            while (Count < records)
            {
                Append(nan, 0);
            }
        }

        public void Put(int frame, float[] record)
        {
            if (record.Length != Width)
            {
                throw new ArgumentException("Record width " + record.Length + " doesn't match channel '" + Name + "' width " + Width + ".");
            }
            int index = frame - First;
            if (index < 0)
            {
                throw new ArgumentException("Frame " + frame + " is before channel '" + Name + "' started (" + First + ").");
            }
            if (index < Count)
            {
                throw new ArgumentException("Channel '" + Name + "' already has frame " + frame + ".");
            }
            PadTo(frame);
            Append(record, 0);
            WrittenInSegment = true;
        }

        public void Put(int frame, float value)
        {
            Put(frame, new[] { value });
        }

        /// <summary>True when every record held equals the first, bit for bit.</summary>
        public bool IsConstant()
        {
            return constant;
        }

        private int FullBlocks { get { return spill != null ? spilled.Count : memBlocks.Count; } }

        /// <summary>Block b's floats (a full block, or the one being filled when b is the last).</summary>
        private float[] Block(int b, float[] scratch)
        {
            if (b < FullBlocks)
            {
                if (spill == null)
                {
                    return memBlocks[b];
                }
                spill.Read(spilled[b], scratch, recordsPerBlock * Width);
                return scratch;
            }
            return current;
        }

        public float At(int frame, int component)
        {
            int index = frame - First;
            if (index < 0 || index >= Count)
            {
                return float.NaN;
            }
            if (constant)
            {
                return first[component];
            }
            int b = index / recordsPerBlock;
            var block = Block(b, new float[recordsPerBlock * Width]);
            return block[(index % recordsPerBlock) * Width + component];
        }

        /// <summary>Calls back with runs of consecutive records (array, records in it), in order.</summary>
        private void ForEachBlock(Action<float[], int> visit)
        {
            if (Count == 0)
            {
                return;
            }
            if (constant)
            {
                for (int i = 0; i < Count; i++)
                {
                    visit(first, 1);
                }
                return;
            }
            float[] scratch = spill != null ? new float[recordsPerBlock * Width] : null;
            int left = Count;
            for (int b = 0; left > 0; b++)
            {
                int n = Math.Min(left, recordsPerBlock);
                visit(Block(b, scratch), n);
                left -= n;
            }
        }

        /// <summary>Writes the first <paramref name="records"/> records as float32 little-endian.</summary>
        internal void WriteRaw(Stream stream, int records)
        {
            var buffer = new byte[64 * 1024];
            int left = records;
            ForEachBlock((block, n) =>
            {
                if (left <= 0)
                {
                    return;
                }
                int floats = Math.Min(left, n) * Width;
                int done = 0;
                while (done < floats)
                {
                    int m = Math.Min(buffer.Length / 4, floats - done);
                    Buffer.BlockCopy(block, done * 4, buffer, 0, m * 4);
                    stream.Write(buffer, 0, m * 4);
                    done += m;
                }
                left -= Math.Min(left, n);
            });
        }

        /// <summary>Writes every record as xor4 chunks.</summary>
        internal void WriteXor4(Stream stream, ChunkEncoder encoder)
        {
            int chunkRecords = Math.Max(1, ChunkFloats / Width);
            var chunk = new float[chunkRecords * Width];
            var prev = new int[Width];
            int held = 0;
            ForEachBlock((block, n) =>
            {
                int at = 0;
                while (at < n)
                {
                    int take = Math.Min(n - at, chunkRecords - held);
                    Array.Copy(block, at * Width, chunk, held * Width, take * Width);
                    held += take;
                    at += take;
                    if (held == chunkRecords)
                    {
                        encoder.Write(stream, chunk, held, Width, prev);
                        held = 0;
                    }
                }
            });
            if (held > 0)
            {
                encoder.Write(stream, chunk, held, Width, prev);
            }
        }
    }
}
