using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

public static class FastFileScan
{
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr h, uint acc, out IntPtr tok);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool LookupPrivilegeValue(string sys, string name, out LUID luid);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool AdjustTokenPrivileges(IntPtr tok, bool all, ref TP newState, uint len, IntPtr prev, IntPtr ret);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("ntdll.dll")] static extern int NtQuerySystemInformation(int cls, IntPtr buf, int len, out int retLen);
    [DllImport("ntdll.dll")] static extern int NtQueryObject(IntPtr handle, int cls, IntPtr buf, int len, out int retLen);
    [DllImport("ntdll.dll")] static extern int NtOpenProcess(out IntPtr ph, uint acc, ref OA oa, ref CID cid);
    [DllImport("ntdll.dll")] static extern int NtDuplicateObject(IntPtr srcProc, IntPtr srcHandle, IntPtr dstProc, ref IntPtr dstHandle, uint access, uint attr, uint options);
    [DllImport("ntdll.dll")] static extern int NtOpenFile(out IntPtr h, uint acc, ref OA oa, IntPtr iosb, uint share, uint opts);

    [StructLayout(LayoutKind.Sequential)] struct LUID { public uint Low; public int High; }
    [StructLayout(LayoutKind.Sequential)] struct TP { public uint Count; public LUID Luid; public uint Attr; }
    [StructLayout(LayoutKind.Sequential)] struct OA { public int Length; public IntPtr RootDir; public IntPtr ObjName; public uint Attr; public IntPtr Sddl; public IntPtr Qos; }
    [StructLayout(LayoutKind.Sequential)] struct CID { public IntPtr UniqueProcess; public IntPtr UniqueThread; }

    // SystemHandleInformation (16) — simple 24-byte entries on x64, returns quickly for File types
    [StructLayout(LayoutKind.Sequential)]
    struct HEntry
    {
        public ushort ProcessId;
        public ushort CreatorBackTraceIndex;
        public byte ObjectTypeIndex;
        public byte HandleAttributes;
        public ushort HandleValue;
        public IntPtr Object;
        public uint GrantedAccess;
    }

    public static void Scan(string suffix)
    {
        IntPtr tok;
        if (OpenProcessToken(GetCurrentProcess(), 0x20 | 0x8, out tok))
        {
            LUID l; LookupPrivilegeValue(null, "SeDebugPrivilege", out l);
            TP tp = new TP { Count = 1, Luid = l, Attr = 2 };
            AdjustTokenPrivileges(tok, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero);
            CloseHandle(tok);
        }

        // Find File object TypeIndex by opening this file and querying its handle type info
        ushort fileTypeIndex = 0;
        IntPtr selfFile;
        string path = @"\??\D:\Ubuntu-F\ext4.vhdx";
        IntPtr uni = Marshal.StringToHGlobalUni(path);
        // UNICODE_STRING struct
        IntPtr us = Marshal.AllocHGlobal(16);
        Marshal.WriteInt16(us, 0, (short)(path.Length * 2));
        Marshal.WriteInt16(us, 2, (short)(path.Length * 2 + 2));
        Marshal.WriteIntPtr(us, 8, uni);
        OA oa = new OA { Length = Marshal.SizeOf(typeof(OA)), ObjName = us };
        int ost = NtOpenFile(out selfFile, 0x80 /*SYNCHRONIZE*/ | 0x80000000, ref oa, IntPtr.Zero, 7, 0x20 | 0x40);
        if (ost == 0)
        {
            // NtQueryObject ObjectTypeInformation = 2? Use TypeIndex via NtQuerySystemInformation single handle: easier: NtQueryObject(dup, 2) returns TypeName
            IntPtr tb = Marshal.AllocHGlobal(256);
            int trl;
            if (NtQueryObject(selfFile, 2, tb, 256, out trl) == 0)
            {
                // find type index by matching name from SystemHandleInformation below
                int ssize = 32 * 1024 * 1024;
                IntPtr smem = Marshal.AllocHGlobal(ssize);
                int srl;
                if (NtQuerySystemInformation(16, smem, ssize, out srl) == 0)
                {
                    int n = Marshal.ReadInt32(smem, 0);
                    int esz = Marshal.SizeOf(typeof(HEntry));
                    IntPtr myobj = Marshal.ReadIntPtr(new IntPtr(smem.ToInt64() + 4 + ((long)n - 1) * esz));
                    for (int i = 0; i < n; i++)
                    {
                        IntPtr p = new IntPtr(smem.ToInt64() + 4 + (long)i * esz);
                        if (Marshal.ReadIntPtr(p, 8) == myobj || Marshal.ReadInt16(p, 4) == selfFile.ToInt64() && Marshal.ReadInt16(p, 0) == 0)
                        {
                            // check by handle value below
                        }
                        if (Marshal.ReadInt16(p, 0) == System.Diagnostics.Process.GetCurrentProcess().Id && Marshal.ReadInt16(p, 4) == selfFile.ToInt64())
                        {
                            fileTypeIndex = Marshal.ReadByte(p, 4 - 2); // layout: pid(2), bt(2), type(1) -> offset 4
                            fileTypeIndex = Marshal.ReadByte(p, 4);
                            break;
                        }
                    }
                }
                Marshal.FreeHGlobal(smem);
            }
            Marshal.FreeHGlobal(tb);
            CloseHandle(selfFile);
        }
        Marshal.FreeHGlobal(us);
        Marshal.FreeHGlobal(uni);
        Console.WriteLine("fileTypeIndex=" + fileTypeIndex);
        if (fileTypeIndex == 0) return;

        int size = 32 * 1024 * 1024;
        IntPtr mem = Marshal.AllocHGlobal(size);
        int rlen;
        while (NtQuerySystemInformation(16, mem, size, out rlen) != 0)
        {
            size *= 2;
            Marshal.FreeHGlobal(mem);
            mem = Marshal.AllocHGlobal(size);
        }
        int total = Marshal.ReadInt32(mem, 0);
        Console.WriteLine("handles16=" + total);
        int entrySize = Marshal.SizeOf(typeof(HEntry)); // on x64 .NET default pack=8 -> 24 bytes
        var byPid = new Dictionary<int, List<ushort>>();
        for (int i = 0; i < total; i++)
        {
            IntPtr p = new IntPtr(mem.ToInt64() + 4 + (long)i * entrySize);
            byte t = Marshal.ReadByte(p, 4);
            if (t != fileTypeIndex) continue;
            int pid = Marshal.ReadInt16(p, 0);
            ushort hv = (ushort)Marshal.ReadInt16(p, 6);
            if (!byPid.TryGetValue(pid, out var list)) { list = new List<ushort>(); byPid[pid] = list; }
            list.Add(hv);
        }
        Console.WriteLine("file handles pids=" + byPid.Count);
        foreach (var kv in byPid)
        {
            IntPtr hp;
            OA poa = new OA { Length = Marshal.SizeOf(typeof(OA)) };
            CID cid = new CID { UniqueProcess = new IntPtr(kv.Key), UniqueThread = IntPtr.Zero };
            if (NtOpenProcess(out hp, 0x40, ref poa, ref cid) != 0) continue;
            foreach (ushort h in kv.Value)
            {
                IntPtr dup = IntPtr.Zero;
                if (NtDuplicateObject(hp, new IntPtr(h), GetCurrentProcess(), ref dup, 0x120089, 0, 0) != 0) continue;
                IntPtr buf = Marshal.AllocHGlobal(1024);
                int rl;
                int qst = NtQueryObject(dup, 1, buf, 1024, out rl);
                if (qst == 0)
                {
                    ushort sl = (ushort)Marshal.ReadInt16(buf, 0);
                    IntPtr sp = Marshal.ReadIntPtr(buf, 8);
                    string s = sl > 0 && sp != IntPtr.Zero ? Marshal.PtrToStringUni(sp, sl / 2) : "";
                    if (s.EndsWith(suffix, StringComparison.OrdinalIgnoreCase))
                    {
                        IntPtr dummy = IntPtr.Zero;
                        int rc = NtDuplicateObject(hp, new IntPtr(h), IntPtr.Zero, ref dummy, 0, 0, 1);
                        Console.WriteLine($"FOUND pid={kv.Key} h=0x{h:x} '{s}' close_rc=0x{rc:x8}");
                    }
                }
                Marshal.FreeHGlobal(buf);
                CloseHandle(dup);
            }
            CloseHandle(hp);
        }
        Marshal.FreeHGlobal(mem);
    }
}
