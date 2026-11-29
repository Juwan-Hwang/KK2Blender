using System;
using System.IO;
using System.Text;

namespace KK2Blender.Format
{
    /// <summary>Writes interleaved float samples (-1..1, as AudioClip.GetData gives them) as a 16-bit PCM
    /// RIFF WAVE file. Unity-free, so the tests can check it.</summary>
    public static class Wav
    {
        public static byte[] Encode(float[] samples, int channels, int frequency)
        {
            if (channels <= 0 || frequency <= 0)
            {
                throw new ArgumentException("channels and frequency must be positive");
            }
            int dataBytes = samples.Length * 2;
            using (var ms = new MemoryStream(44 + dataBytes))
            using (var w = new BinaryWriter(ms))
            {
                w.Write(Encoding.ASCII.GetBytes("RIFF"));
                w.Write(36 + dataBytes);
                w.Write(Encoding.ASCII.GetBytes("WAVE"));
                w.Write(Encoding.ASCII.GetBytes("fmt "));
                w.Write(16);
                w.Write((short)1); // PCM
                w.Write((short)channels);
                w.Write(frequency);
                w.Write(frequency * channels * 2);
                w.Write((short)(channels * 2));
                w.Write((short)16);
                w.Write(Encoding.ASCII.GetBytes("data"));
                w.Write(dataBytes);
                foreach (float s in samples)
                {
                    float c = float.IsNaN(s) ? 0f : Math.Max(-1f, Math.Min(1f, s));
                    w.Write((short)Math.Round(c * 32767f));
                }
                w.Flush();
                return ms.ToArray();
            }
        }
    }
}
