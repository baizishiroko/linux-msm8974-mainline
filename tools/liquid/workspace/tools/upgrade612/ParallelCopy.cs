using System;
using System.Collections.Concurrent;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

public static class ParallelSparseCopy
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFile(string lpFileName, uint dwDesiredAccess, uint dwShareMode,
        IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool DeviceIoControl(SafeFileHandle hDevice, uint dwIoControlCode,
        IntPtr lpInBuffer, uint nInBufferSize, IntPtr lpOutBuffer, uint nOutBufferSize,
        out uint lpBytesReturned, IntPtr lpOverlapped);

    const uint GENERIC_READ = 0x80000000;
    const uint GENERIC_WRITE = 0x40000000;
    const uint FILE_SHARE_ALL = 0x7;
    const uint OPEN_EXISTING = 3;
    const uint CREATE_ALWAYS = 2;
    const uint FILE_FLAG_NO_BUFFERING = 0x20000000;
    const uint FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000;
    const uint FSCTL_SET_SPARSE = 0x000900C4;

    static void ZeroRange(FileStream fs, long offset, long length)
    {
        const int chunkSize = 16 * 1024 * 1024;
        byte[] zeros = new byte[chunkSize];
        fs.Seek(offset, SeekOrigin.Begin);
        long rem = length;
        while (rem > 0)
        {
            int w = (int)Math.Min(rem, chunkSize);
            fs.Write(zeros, 0, w);
            rem -= w;
        }
    }

    public static void Run(string srcPath, string dstPath, int workers)
    {
        long total;
        using (var sfs = new FileStream(srcPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        {
            total = sfs.Length;
        }

        using (var dst = CreateFile(dstPath, GENERIC_WRITE | GENERIC_READ, FILE_SHARE_ALL, IntPtr.Zero, CREATE_ALWAYS, FILE_FLAG_SEQUENTIAL_SCAN, IntPtr.Zero))
        {
            if (dst.IsInvalid) throw new Exception("Create dst failed " + Marshal.GetLastWin32Error());
            uint ret;
            DeviceIoControl(dst, FSCTL_SET_SPARSE, IntPtr.Zero, 0, IntPtr.Zero, 0, out ret, IntPtr.Zero);
            using (var dstFs = new FileStream(dst, FileAccess.Write)) { dstFs.SetLength(total); }
        }
        SafeFileHandle srcHandle = CreateFile(srcPath, GENERIC_READ, FILE_SHARE_ALL, IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
        SafeFileHandle dstHandle = CreateFile(dstPath, GENERIC_WRITE, FILE_SHARE_ALL, IntPtr.Zero, 3, 0, IntPtr.Zero);

        // Open shared streams per worker
        var streams = new FileStream[workers];
        for (int i = 0; i < workers; i++)
        {
            streams[i] = new FileStream(dstPath, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite | FileShare.Delete);
        }

        const int CHUNK = 16 * 1024 * 1024;
        long numChunks = (total + CHUNK - 1) / CHUNK;
        var queue = new ConcurrentQueue<long>();
        for (long i = 0; i < numChunks; i++) queue.Enqueue(i);

        long done = 0, writtenBytes = 0;
        var t0 = DateTime.Now;
        var tasks = new Task[workers];
        for (int t = 0; t < workers; t++)
        {
            tasks[t] = Task.Run(() =>
            {
                while (queue.TryDequeue(out long idx))
                {
                    long off = idx * CHUNK;
                    int len = (int)Math.Min(CHUNK, total - off);
                    byte[] buf = new byte[len];
                    int read = 0;
                    while (read < len)
                    {
                        int r = RandomAccess.Read(srcHandle, buf.AsSpan(read, len - read), off + read);
                        if (r == 0) throw new EndOfStreamException();
                        read += r;
                    }
                    // check if non-zero in 64KB blocks
                    int nzBlocks = 0;
                    for (int p = 0; p < len; p += 65536)
                    {
                        int end = Math.Min(p + 65536, len);
                        bool nz = false;
                        for (int j = p; j < end; j += 4)
                        {
                            if (buf[j] != 0 || (j + 3 < end && (buf[j + 1] != 0 || buf[j + 2] != 0 || buf[j + 3] != 0)))
                            {
                                nz = true; break;
                            }
                        }
                        if (nz) nzBlocks++;
                    }
                    if (nzBlocks > 0)
                    {
                        // write non-zero subranges
                        int pos = 0;
                        while (pos < len)
                        {
                            while (pos < len)
                            {
                                int end = Math.Min(pos + 65536, len);
                                bool nz = false;
                                for (int j = pos; j < end; j += 4)
                                {
                                    if (buf[j] != 0 || (j + 3 < end && (buf[j + 1] != 0 || buf[j + 2] != 0 || buf[j + 3] != 0))) { nz = true; break; }
                                }
                                if (nz) break;
                                pos += 65536;
                            }
                            if (pos >= len) break;
                            int wstart = pos;
                            while (pos < len)
                            {
                                int end = Math.Min(pos + 65536, len);
                                bool nz = false;
                                for (int j = pos; j < end; j += 4)
                                {
                                    if (buf[j] != 0 || (j + 3 < end && (buf[j + 1] != 0 || buf[j + 2] != 0 || buf[j + 3] != 0))) { nz = true; break; }
                                }
                                if (!nz) break;
                                pos = end;
                            }
                            int wlen = pos - wstart;
                            // 512-byte align length for write (all lengths multiples of 65536 except last)
                            int woff = 0;
                            while (woff < wlen)
                            {
                                RandomAccess.Write(dstHandle, buf.AsSpan(wstart + woff, wlen - woff), off + wstart + woff);
                                woff += wlen;
                            }
                            Interlocked.Add(ref writtenBytes, wlen);
                        }
                    }
                    long d = Interlocked.Increment(ref done);
                    if (d % 64 == 0 || d == numChunks)
                    {
                        double sec = (DateTime.Now - t0).TotalSeconds;
                        Console.WriteLine($"{d * 100.0 / numChunks:F1}% ({d}/{numChunks} chunks), {((double)d * CHUNK / sec) / (1 << 20):F0} MB/s read, written {writtenBytes / (1L << 30)} GB, {sec:F0}s");
                    }
                }
            });
        }
        Task.WaitAll(tasks);
        foreach (var s in streams) { s.Dispose(); }
        srcHandle.Dispose();
        dstHandle.Dispose();
        Console.WriteLine("DONE");
    }
}
