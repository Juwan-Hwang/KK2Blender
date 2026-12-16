using System;
using System.IO;
using System.Runtime.InteropServices;

namespace KK2Blender
{
    /// <summary>Free space on the drive of a folder (Windows), or -1 when it can't be told.</summary>
    internal static class DiskSpace
    {
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool GetDiskFreeSpaceEx(string directory, out ulong freeForUser, out ulong total, out ulong totalFree);

        public static long Free(string folder)
        {
            try
            {
                ulong free, total, totalFree;
                string dir = Directory.Exists(folder) ? folder : Path.GetPathRoot(Path.GetFullPath(folder));
                if (GetDiskFreeSpaceEx(dir, out free, out total, out totalFree))
                {
                    return (long)Math.Min(free, (ulong)long.MaxValue);
                }
            }
            catch (Exception)
            {
                // Not Windows, or the call isn't there: try the framework's way.
            }
            try
            {
                return new DriveInfo(Path.GetPathRoot(Path.GetFullPath(folder))).AvailableFreeSpace;
            }
            catch (Exception)
            {
                return -1;
            }
        }
    }
}
