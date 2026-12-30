using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public class LqAdb
{
    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct GUID
    {
        public uint Data1;
        public ushort Data2;
        public ushort Data3;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 8)]
        public byte[] Data4;

        public static GUID GuidToStruct(Guid g)
        {
            byte[] b = g.ToByteArray();
            GUID r = new GUID();
            r.Data1 = BitConverter.ToUInt32(b, 0);
            r.Data2 = BitConverter.ToUInt16(b, 4);
            r.Data3 = BitConverter.ToUInt16(b, 6);
            r.Data4 = new byte[8];
            Array.Copy(b, 8, r.Data4, 0, 8);
            return r;
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct SP_DEVICE_INTERFACE_DATA
    {
        public uint cbSize;
        public GUID InterfaceClassGuid;
        public uint Flags;
        public IntPtr Reserved;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct USB_INTERFACE_DESCRIPTOR
    {
        public byte bLength;
        public byte bDescriptorType;
        public byte bInterfaceNumber;
        public byte bAlternateSetting;
        public byte bNumEndpoints;
        public byte bInterfaceClass;
        public byte bInterfaceSubClass;
        public byte bInterfaceProtocol;
        public byte iInterface;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct WINUSB_PIPE_INFORMATION
    {
        public uint PipeType;
        public byte PipeId;
        public ushort MaximumPacketSize;
        public byte Interval;
    }

    [DllImport("setupapi.dll", SetLastError = true)]
    static extern IntPtr SetupDiGetClassDevsW(ref GUID ClassGuid, string Enumerator, IntPtr hwndParent, uint Flags);

    [DllImport("setupapi.dll", SetLastError = true)]
    static extern bool SetupDiEnumDeviceInterfaces(IntPtr hDeviceInfoSet, IntPtr DeviceInfoData, ref GUID InterfaceClassGuid, uint MemberIndex, ref SP_DEVICE_INTERFACE_DATA DeviceInterfaceData);

    [DllImport("setupapi.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetupDiGetDeviceInterfaceDetailW(IntPtr hDeviceInfoSet, ref SP_DEVICE_INTERFACE_DATA DeviceInterfaceData, IntPtr DeviceInterfaceDetailData, uint DeviceInterfaceDetailDataSize, ref uint RequiredSize, IntPtr DeviceInfoData);

    [DllImport("setupapi.dll")]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr hDeviceInfoSet);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateFileW(string lpFileName, uint dwDesiredAccess, uint dwShareMode, IntPtr lpSecurityAttributes, uint dwCreationDisposition, uint dwFlagsAndAttributes, IntPtr hTemplateFile);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool CloseHandle(IntPtr hObject);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_Initialize(IntPtr DeviceHandle, out IntPtr InterfaceHandle);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_Free(IntPtr InterfaceHandle);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_SetPipePolicy(IntPtr InterfaceHandle, byte PipeID, uint PolicyType, uint ValueLength, ref uint Value);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_QueryInterfaceSettings(IntPtr InterfaceHandle, byte AlternateInterfaceNumber, ref USB_INTERFACE_DESCRIPTOR UsbAltInterfaceDescriptor);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_QueryPipe(IntPtr InterfaceHandle, byte AlternateInterfaceNumber, byte PipeIndex, ref WINUSB_PIPE_INFORMATION PipeInformation);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_WritePipe(IntPtr InterfaceHandle, byte PipeID, byte[] Buffer, uint BufferLength, out uint LengthTransferred, IntPtr Overlapped);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_ReadPipe(IntPtr InterfaceHandle, byte PipeID, byte[] Buffer, uint BufferLength, out uint LengthTransferred, IntPtr Overlapped);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_ResetPipe(IntPtr InterfaceHandle, byte PipeID);

    [DllImport("winusb.dll", SetLastError = true)]
    static extern bool WinUsb_FlushPipe(IntPtr InterfaceHandle, byte PipeID);

    IntPtr hDev, hInt;
    byte epIn = 0x81, epOut = 0x01;
    uint localId = 1;

    public static string FindDevicePath(string guidStr, string serialSub)
    {
        GUID g = GUID.GuidToStruct(new Guid(guidStr));
        IntPtr hinfo = SetupDiGetClassDevsW(ref g, null, IntPtr.Zero, 0x2 | 0x10);
        if (hinfo == new IntPtr(-1)) throw new Win32Exception(Marshal.GetLastWin32Error(), "SetupDiGetClassDevs failed");
        try
        {
            uint idx = 0;
            while (true)
            {
                SP_DEVICE_INTERFACE_DATA d = new SP_DEVICE_INTERFACE_DATA();
                d.cbSize = (uint)Marshal.SizeOf(typeof(SP_DEVICE_INTERFACE_DATA));
                if (!SetupDiEnumDeviceInterfaces(hinfo, IntPtr.Zero, ref g, idx, ref d)) break;
                idx++;
                if ((d.Flags & 1) == 0) continue;
                uint need = 0;
                SetupDiGetDeviceInterfaceDetailW(hinfo, ref d, IntPtr.Zero, 0, ref need, IntPtr.Zero);
                IntPtr buf = Marshal.AllocHGlobal((int)need);
                try
                {
                    // cbSize for SP_DEVICE_INTERFACE_DETAIL_DATA_W on x64 is 8
                    Marshal.WriteInt32(buf, IntPtr.Size == 8 ? 8 : 4 + Marshal.SystemDefaultCharSize);
                    if (SetupDiGetDeviceInterfaceDetailW(hinfo, ref d, buf, need, ref need, IntPtr.Zero))
                    {
                        string path = Marshal.PtrToStringUni(new IntPtr(buf.ToInt64() + (IntPtr.Size == 8 ? 4 : 4)));
                        if (serialSub == null || path.ToLowerInvariant().Contains(serialSub.ToLowerInvariant()))
                            return path;
                    }
                }
                finally { Marshal.FreeHGlobal(buf); }
            }
        }
        finally { SetupDiDestroyDeviceInfoList(hinfo); }
        return null;
    }

    public void Open(string guidStr, string serialSub)
    {
        string path = FindDevicePath(guidStr, serialSub);
        if (path == null) throw new Exception("Device interface not found for " + guidStr);
        Console.WriteLine("Opening path: " + path);
        hDev = CreateFileW(path, 0xC0000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero); // synchronous handle
        if (hDev == new IntPtr(-1) || hDev == IntPtr.Zero)
            throw new Win32Exception(Marshal.GetLastWin32Error(), "CreateFile failed");
        if (!WinUsb_Initialize(hDev, out hInt))
            throw new Win32Exception(Marshal.GetLastWin32Error(), "WinUsb_Initialize failed");

        USB_INTERFACE_DESCRIPTOR desc = new USB_INTERFACE_DESCRIPTOR();
        WinUsb_QueryInterfaceSettings(hInt, 0, ref desc);
        byte numEps = desc.bNumEndpoints;
        Console.WriteLine($"bNumEndpoints={numEps}, ifaceClass={desc.bInterfaceClass}");
        for (byte i = 0; i < numEps && i < 8; i++)
        {
            WINUSB_PIPE_INFORMATION pi = new WINUSB_PIPE_INFORMATION();
            if (WinUsb_QueryPipe(hInt, 0, i, ref pi))
            {
                Console.WriteLine($"Pipe {i}: id=0x{pi.PipeId:X2} type={pi.PipeType} max={pi.MaximumPacketSize}");
                if (pi.PipeType == 2)
                {
                    if ((pi.PipeId & 0x80) != 0) epIn = pi.PipeId;
                    else epOut = pi.PipeId;
                }
            }
        }
        // Reset pipes cleanly
        WinUsb_ResetPipe(hInt, epIn);
        WinUsb_FlushPipe(hInt, epIn);
        WinUsb_ResetPipe(hInt, epOut);
        WinUsb_FlushPipe(hInt, epOut);
        uint timeout = 2000;
        WinUsb_SetPipePolicy(hInt, epIn, 3, 4, ref timeout);
        WinUsb_SetPipePolicy(hInt, epOut, 3, 4, ref timeout);
    }

    static byte[] MakePkt(uint cmd, uint a0, uint a1, byte[] payload)
    {
        uint len = payload == null ? 0u : (uint)payload.Length;
        uint crc = 0;
        if (payload != null) foreach (byte b in payload) crc += b;
        byte[] res = new byte[24 + len];
        BitConverter.GetBytes(cmd).CopyTo(res, 0);
        BitConverter.GetBytes(a0).CopyTo(res, 4);
        BitConverter.GetBytes(a1).CopyTo(res, 8);
        BitConverter.GetBytes(len).CopyTo(res, 12);
        BitConverter.GetBytes(crc).CopyTo(res, 16);
        BitConverter.GetBytes(cmd ^ 0xffffffff).CopyTo(res, 20);
        if (len > 0) Array.Copy(payload, 0, res, 24, (int)len);
        return res;
    }

    void WriteAll(byte[] data)
    {
        int off = 0;
        while (off < data.Length)
        {
            uint chunk = (uint)Math.Min(16384, data.Length - off);
            byte[] buf = new byte[chunk];
            Array.Copy(data, off, buf, 0, (int)chunk);
            uint written;
            if (!WinUsb_WritePipe(hInt, epOut, buf, chunk, out written, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "WritePipe failed");
            if (written == 0) throw new Exception("WritePipe wrote 0 bytes");
            off += (int)written;
        }
    }

    byte[] ReadSome(int maxLen)
    {
        byte[] buf = new byte[maxLen];
        uint n;
        bool ok = WinUsb_ReadPipe(hInt, epIn, buf, (uint)maxLen, out n, IntPtr.Zero);
        if (!ok)
        {
            int err = Marshal.GetLastWin32Error();
            if (err == 121 || err == 995) return new byte[0]; // timeout
            throw new Win32Exception(err, "ReadPipe failed");
        }
        byte[] outb = new byte[n];
        Array.Copy(buf, outb, (int)n);
        return outb;
    }

    bool ReadExact(byte[] dest, int len)
    {
        int got = 0;
        while (got < len)
        {
            byte[] chunk = ReadSome(len - got);
            if (chunk.Length == 0) return false;
            Array.Copy(chunk, 0, dest, got, chunk.Length);
            got += chunk.Length;
        }
        return true;
    }

    public string Connect()
    {
        WriteAll(MakePkt(0x4e584e43, 0x01000000, 1048576, Encoding.ASCII.GetBytes("host::\0")));
        DateTime end = DateTime.Now.AddSeconds(10);
        while (DateTime.Now < end)
        {
            byte[] hdr = new byte[24];
            if (!ReadExact(hdr, 24)) continue;
            uint cmd = BitConverter.ToUInt32(hdr, 0);
            uint a0 = BitConverter.ToUInt32(hdr, 4);
            uint a1 = BitConverter.ToUInt32(hdr, 8);
            uint len = BitConverter.ToUInt32(hdr, 12);
            byte[] pay = new byte[len];
            if (len > 0) ReadExact(pay, (int)len);
            Console.WriteLine($"RX cmd=0x{cmd:X8} a0={a0} a1={a1} len={len}");
            if (cmd == 0x4e584e43) // CNXN
                return Encoding.ASCII.GetString(pay).TrimEnd('\0');
            if (cmd == 0x45534c43) throw new Exception("Device sent CLSE");
            if (cmd == 0x4e455344) throw new Exception("Device sent AUTH");
        }
        throw new Exception("Connect timed out");
    }

    public byte[] Shell(string cmd, int timeoutSec = 30)
    {
        uint lid = localId++;
        uint rid = 0;
        WriteAll(MakePkt(0x4e45504f, lid, 0, Encoding.ASCII.GetBytes("shell:" + cmd + "\0")));
        MemoryStream ms = new MemoryStream();
        DateTime end = DateTime.Now.AddSeconds(timeoutSec);
        while (DateTime.Now < end)
        {
            byte[] hdr = new byte[24];
            if (!ReadExact(hdr, 24)) continue;
            uint c = BitConverter.ToUInt32(hdr, 0);
            uint a0 = BitConverter.ToUInt32(hdr, 4);
            uint a1 = BitConverter.ToUInt32(hdr, 8);
            uint len = BitConverter.ToUInt32(hdr, 12);
            byte[] pay = new byte[len];
            if (len > 0) ReadExact(pay, (int)len);
            if (c == 0x59414b4f) // OKAY
            {
                rid = a0;
            }
            else if (c == 0x45525457) // WRTE
            {
                ms.Write(pay, 0, pay.Length);
                WriteAll(MakePkt(0x59414b4f, lid, a0, null));
            }
            else if (c == 0x45534c43) // CLSE
            {
                WriteAll(MakePkt(0x45534c43, lid, a0, null));
                break;
            }
        }
        return ms.ToArray();
    }

    public void Close()
    {
        try { if (hInt != IntPtr.Zero) WinUsb_Free(hInt); } catch { }
        try { if (hDev != IntPtr.Zero) CloseHandle(hDev); } catch { }
        hInt = IntPtr.Zero; hDev = IntPtr.Zero;
    }

    public static int Main(string[] args)
    {
        string mode = args.Length > 0 ? args[0] : "shell";
        if (mode == "info")
        {
            Console.WriteLine("Info mode: checking pipes without reset");
        }
        string guid = "{f72fe0d4-cbcb-407d-8814-9ed673d0dd6b}";
        LqAdb c = new LqAdb();
        try
        {
            c.Open(guid, "0123456789abcdef");
            string banner = c.Connect();
            Console.WriteLine("Banner: " + banner);
            string scmd = args.Length > 0 ? string.Join(" ", args) : "id";
            byte[] res = c.Shell(scmd, 60);
            File.WriteAllBytes(@"G:\msm8974\tools\upgrade612\last_shell_out.bin", res);
            Console.WriteLine("Shell bytes: " + res.Length);
            Console.WriteLine(Encoding.UTF8.GetString(res, 0, Math.Min(res.Length, 4000)));
        }
        catch (Exception ex)
        {
            Console.WriteLine("ERROR: " + ex.Message);
        }
        finally { c.Close(); }
        return 0;
    }
}
