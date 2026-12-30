using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class FileHandleCloser
{
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr h, uint acc, out IntPtr tok);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool LookupPrivilegeValue(string sys, string name, out LUID luid);
    [DllImport("advapi32.dll", SetLastError = true)] static extern bool AdjustTokenPrivileges(IntPtr tok, bool all, ref TP newState, uint len, IntPtr prev, IntPtr ret);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);

    [StructLayout(LayoutKind.Sequential)] struct LUID { public uint Low; public int High; }
    [StructLayout(LayoutKind.Sequential)] struct TP { public uint Count; public LUID Luid; public uint Attr; }

    [DllImport("ntdll.dll")]
    static extern int NtQuerySystemInformation(int cls, IntPtr buf, int len, out int retLen);
    [DllImport("ntdll.dll")]
    static extern int NtQueryObject(IntPtr handle, int cls, IntPtr buf, int len, out int retLen);
    [DllImport("ntdll.dll")]
    static extern int NtOpenProcess(out IntPtr ph, uint acc, ref OA oa, ref CID cid);
    [DllImport("ntdll.dll")]
    static extern int NtDuplicateObject(IntPtr srcProc, IntPtr srcHandle, IntPtr dstProc, ref IntPtr dstHandle, uint access, uint attr, uint options);

    [StructLayout(LayoutKind.Sequential)] struct OA { public int Length; public IntPtr RootDir; public IntPtr ObjName; public uint Attr; public IntPtr Sddl; public IntPtr Qos; }
    [StructLayout(LayoutKind.Sequential)] struct CID { public IntPtr UniqueProcess; public IntPtr UniqueThread; }

    [StructLayout(LayoutKind.Sequential)]
    struct SH_ENTRY
    {
        public IntPtr Object;
        public UIntPtr UniqueProcessId;
        public IntPtr HandleValue;
        public uint GrantedAccess;
        public ushort CreatorBackTraceIndex;
        public ushort ObjectTypeIndex;
        public uint HandleAttributes;
        public uint Reserved;
    }

    static void EnableDebug()
    {
        IntPtr tok;
        if (OpenProcessToken(GetCurrentProcess(), 0x20 | 0x8, out tok))
        {
            LUID l;
            LookupPrivilegeValue(null, "SeDebugPrivilege", out l);
            TP tp = new TP { Count = 1, Luid = l, Attr = 2 };
            AdjustTokenPrivileges(tok, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero);
            CloseHandle(tok);
        }
    }

    static string GetHandleName(IntPtr srcProc, IntPtr handle)
    {
        // Duplicate handle into current process so NtQueryObject is safe/fast
        IntPtr dup = IntPtr.Zero;
        int st = NtDuplicateObject(srcProc, handle, GetCurrentProcess(), ref dup, 0, 0, 2 /*DUPLICATE_SAME_ACCESS*/);
        if (st != 0) return null;
        try
        {
            // ObjectNameInformation = 1
            int need = 1024, retLen = 0;
            for (int i = 0; i < 3; i++)
            {
                IntPtr buf = Marshal.AllocHGlobal(need);
                try
                {
                    st = NtQueryObject(dup, 1, buf, need, out retLen);
                    if (st == 0)
                    {
                        ushort length = (ushort)Marshal.ReadInt16(buf, 0);
                        IntPtr strPtr = Marshal.ReadIntPtr(buf, 8);
                        if (length > 0 && strPtr != IntPtr.Zero)
                            return Marshal.PtrToStringUni(strPtr, length / 2);
                        return "";
                    }
                    need = retLen > 0 ? retLen + 256 : need * 2;
                }
                finally { Marshal.FreeHGlobal(buf); }
            }
            return null;
        }
        finally { CloseHandle(dup); }
    }

    public static int CloseAllMatching(string targetSuffix)
    {
        EnableDebug();
        int size = 16 * 1024 * 1024;
        IntPtr mem = Marshal.AllocHGlobal(size);
        try
        {
            int retLen, st;
            while ((st = NtQuerySystemInformation(64 /*SystemExtendedHandleInformation*/, mem, size, out retLen)) != 0)
            {
                if (st != unchecked((int)0xC0000004)) { Console.WriteLine("NtQSI failed " + st.ToString("x8")); return -1; }
                size = Math.Max(size * 2, retLen + 1024 * 1024);
                Marshal.FreeHGlobal(mem);
                mem = Marshal.AllocHGlobal(size);
            }
            long count = (long)Marshal.ReadIntPtr(mem, 0).ToInt64();
            Console.WriteLine("Total system handles: " + count);
            int entrySize = Marshal.SizeOf(typeof(SH_ENTRY));
            long baseOff = IntPtr.Size == 8 ? 16 : 8;

            // Group handles by process PID
            var byPid = new Dictionary<int, List<IntPtr>>();
            for (long i = 0; i < count; i++)
            {
                long addr = mem.ToInt64() + baseOff + i * entrySize;
                int pid = (int)Marshal.ReadIntPtr(new IntPtr(addr + 8)).ToInt64();
                IntPtr hv = Marshal.ReadIntPtr(new IntPtr(addr + 16));
                if (!byPid.TryGetValue(pid, out var list)) { list = new List<IntPtr>(); byPid[pid] = list; }
                list.Add(hv);
            }

            int closed = 0;
            foreach (var kv in byPid)
            {
                IntPtr hp;
                OA oa = new OA { Length = Marshal.SizeOf(typeof(OA)) };
                CID cid = new CID { UniqueProcess = new IntPtr(kv.Key), UniqueThread = IntPtr.Zero };
                if (NtOpenProcess(out hp, 0x40, ref oa, ref cid) != 0) continue; // PROCESS_DUP_HANDLE
                try
                {
                    foreach (IntPtr h in kv.Value)
                    {
                        string name = GetHandleName(hp, h);
                        if (name != null && name.EndsWith(targetSuffix, StringComparison.OrdinalIgnoreCase))
                        {
                            IntPtr outDup = IntPtr.Zero;
                            int rc = NtDuplicateObject(hp, h, IntPtr.Zero, ref outDup, 0, 0, 1 /*DUPLICATE_CLOSE_SOURCE*/);
                            Console.WriteLine($"PID {kv.Key} handle {h.ToInt64():x} '{name}' close_source rc=0x{rc:x8}");
                            if (rc == 0) closed++;
                        }
                    }
                }
                finally { CloseHandle(hp); }
            }
            return closed;
        }
        finally { Marshal.FreeHGlobal(mem); }
    }
}
