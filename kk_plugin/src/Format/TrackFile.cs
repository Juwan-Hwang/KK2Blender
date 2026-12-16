using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace KK2Blender.Format
{
    /// <summary>
    /// A set of per-frame channels, written to one ".k2t" track file (see docs/bake-format.md).
    ///
    /// A channel is a named stream of fixed-width float32 records, one per frame, from the frame it
    /// first appeared on. Frames where the source didn't exist (an outfit object that was destroyed
    /// and rebuilt) hold NaN. A channel whose every record is identical is stored once and flagged
    /// "constant" on write.
    /// </summary>
    public sealed class TrackSet
    {
        public const string Magic = "K2T1";

        private readonly Dictionary<string, Channel> byName = new Dictionary<string, Channel>();
        private readonly List<Channel> order = new List<Channel>();
        private SpillStore spill;

        public int FrameCount { get; private set; }

        public IList<Channel> Channels { get { return order; } }

        /// <summary>
        /// Keeps the recorded data in a scratch file in this folder instead of in memory, so long clips with
        /// many characters or animated props don't run Studio out of memory. Each channel holds at most one
        /// small block in memory. Set before the first frame; the file is deleted on Save or Dispose.
        /// </summary>
        public void SpillTo(string folder)
        {
            if (order.Count > 0)
            {
                throw new InvalidOperationException("SpillTo must be called before any channel is recorded.");
            }
            spill = new SpillStore(folder);
        }

        /// <summary>Starts frame <paramref name="frame"/>. Frames must be begun in order, from 0.</summary>
        public void BeginFrame(int frame)
        {
            if (frame != FrameCount)
            {
                throw new InvalidOperationException("Frames must be recorded in order: expected " + FrameCount + ", got " + frame + ".");
            }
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
            ch = new Channel(name, kind, width, FrameCount - 1, spill);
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

        /// <summary>Writes the file: magic, u32 header length, UTF-8 JSON header, then each channel's float32 data.</summary>
        public void Save(Stream stream, JsonObject extraHeader = null)
        {
            if (!BitConverter.IsLittleEndian)
            {
                throw new NotSupportedException("Big-endian hosts are not supported.");
            }
            var channels = new List<object>();
            long offset = 0;
            foreach (var ch in order)
            {
                ch.PadTo(FrameCount);
                bool constant = ch.IsConstant();
                int count = constant ? 1 : ch.Count;
                var info = new JsonObject()
                    .Set("name", ch.Name)
                    .Set("kind", ch.Kind)
                    .Set("width", ch.Width)
                    .Set("start", ch.Start)
                    .Set("count", ch.Count)
                    .Set("constant", constant)
                    .Set("offset", offset);
                channels.Add(info);
                offset += (long)count * ch.Width * 4L;
            }

            var header = extraHeader ?? new JsonObject();
            header.Set("frame_count", FrameCount);
            header.Set("channels", channels);
            byte[] headerBytes = Encoding.UTF8.GetBytes(JsonWriter.Write(header, false));
            // Pad the header so the float data starts on a 4-byte boundary (numpy reads it in place).
            int pad = (4 - (headerBytes.Length % 4)) % 4;

            var w = new BinaryWriter(stream);
            w.Write(Encoding.ASCII.GetBytes(Magic));
            w.Write((uint)(headerBytes.Length + pad));
            w.Write(headerBytes);
            for (int i = 0; i < pad; i++)
            {
                w.Write((byte)' ');
            }
            w.Flush();
            var buffer = new byte[64 * 1024];
            foreach (var ch in order)
            {
                ch.WriteTo(stream, ch.IsConstant() ? 1 : ch.Count, buffer);
            }
            stream.Flush();
        }

        public void Save(string path, JsonObject extraHeader = null)
        {
            using (var f = File.Create(path))
            {
                Save(f, extraHeader);
            }
            Dispose();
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
            Write(data, 0, count);
            return at;
        }

        private void Write(float[] data, int start, int count)
        {
            int n = count * 4;
            if (bytes.Length < n)
            {
                bytes = new byte[n];
            }
            Buffer.BlockCopy(data, start * 4, bytes, 0, n);
            file.Write(bytes, 0, n);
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

        private readonly SpillStore spill;
        private readonly int recordsPerBlock;
        private readonly List<float[]> memBlocks = new List<float[]>();
        private readonly List<long> spilled = new List<long>();
        private float[] current;
        private int currentRecords;
        private float[] first;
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
            this.spill = spill;
            recordsPerBlock = Math.Max(1, BlockFloats / width);
        }

        public Channel(string name, string kind, int width, int start) : this(name, kind, width, start, null)
        {
        }

        public string Name { get; private set; }
        public string Kind { get; private set; }
        public int Width { get; private set; }

        /// <summary>The first frame this channel has a record for.</summary>
        public int Start { get; private set; }

        /// <summary>How many records it holds, from Start.</summary>
        public int Count { get; private set; }

        private void Append(float[] record, int offset)
        {
            if (first == null)
            {
                first = new float[Width];
                Array.Copy(record, offset, first, 0, Width);
            }
            else if (constant)
            {
                for (int c = 0; c < Width; c++)
                {
                    float a = first[c];
                    float b = record[offset + c];
                    if (a != b && !(float.IsNaN(a) && float.IsNaN(b)))
                    {
                        constant = false;
                        break;
                    }
                }
            }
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

        /// <summary>Fills NaN records up to (not including) frame-relative index.</summary>
        public void PadTo(int frameEnd)
        {
            int records = frameEnd - Start;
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
            int index = frame - Start;
            if (index < 0)
            {
                throw new ArgumentException("Frame " + frame + " is before channel '" + Name + "' started (" + Start + ").");
            }
            if (index < Count)
            {
                throw new ArgumentException("Channel '" + Name + "' already has frame " + frame + ".");
            }
            PadTo(frame);
            Append(record, 0);
        }

        public void Put(int frame, float value)
        {
            Put(frame, new[] { value });
        }

        /// <summary>True when every record equals the first, bit for bit (NaN equal to NaN).</summary>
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
            int index = frame - Start;
            if (index < 0 || index >= Count)
            {
                return float.NaN;
            }
            int b = index / recordsPerBlock;
            var block = Block(b, new float[recordsPerBlock * Width]);
            return block[(index % recordsPerBlock) * Width + component];
        }

        /// <summary>Writes the first <paramref name="records"/> records as float32 little-endian.</summary>
        internal void WriteTo(Stream stream, int records, byte[] buffer)
        {
            float[] scratch = spill != null ? new float[recordsPerBlock * Width] : null;
            int left = records;
            for (int b = 0; left > 0; b++)
            {
                var block = Block(b, scratch);
                int n = Math.Min(left, recordsPerBlock) * Width;
                int done = 0;
                while (done < n)
                {
                    int m = Math.Min(buffer.Length / 4, n - done);
                    Buffer.BlockCopy(block, done * 4, buffer, 0, m * 4);
                    stream.Write(buffer, 0, m * 4);
                    done += m;
                }
                left -= Math.Min(left, recordsPerBlock);
            }
        }
    }
}
