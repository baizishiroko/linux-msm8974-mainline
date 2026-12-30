#!/usr/bin/env python3
"""Direct WinUSB ADB client (bypasses adb.exe, driver GUIDs, and TCP 5037)."""
import ctypes
import struct
import sys
import time
from ctypes import wintypes

k32 = ctypes.windll.kernel32
wusb = ctypes.windll.winusb

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 1
FILE_SHARE_WRITE = 2
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


def make_guid(s):
    parts = s.strip("{}").split("-")
    g = GUID()
    g.Data1 = int(parts[0], 16)
    g.Data2 = int(parts[1], 16)
    g.Data3 = int(parts[2], 16)
    b = bytes.fromhex(parts[3] + parts[4])
    for i, x in enumerate(b):
        g.Data4[i] = x
    return g


class WINUSB_PIPE_INFORMATION(ctypes.Structure):
    _fields_ = [("PipeType", wintypes.ULONG), ("PipeId", ctypes.c_ubyte),
                ("MaximumPacketSize", wintypes.USHORT), ("Interval", ctypes.c_ubyte)]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", GUID),
                ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


setupapi = ctypes.windll.setupapi

k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
wusb.WinUsb_Initialize.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HANDLE)]
wusb.WinUsb_Free.argtypes = [wintypes.HANDLE]
wusb.WinUsb_WritePipe.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p]
wusb.WinUsb_ReadPipe.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), ctypes.c_void_p]
wusb.WinUsb_SetPipePolicy.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p]
wusb.WinUsb_QueryInterfaceSettings.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, ctypes.c_void_p]
wusb.WinUsb_QueryPipe.argtypes = [wintypes.HANDLE, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_void_p]
setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]


def find_winusb_paths():
    # Enumerate present devices via SetupDiGetClassDevs(NULL, "USB", ...) and get their DeviceInstance
    # Simpler: query known USB symbolic link via CM_Get_Device_Interface_List on USB_DEVICE_GUID {a5dcbf10-...}
    cfgmgr = ctypes.windll.cfgmgr32
    USB_DEVICE_GUID = make_guid("{a5dcbf10-6530-11d2-901f-00c04fb951ed}")
    required_len = wintypes.ULONG(0)
    # CR_BUFFER_SMALL = 26
    cfgmgr.CM_Get_Device_Interface_List_SizeW(ctypes.byref(required_len), ctypes.byref(USB_DEVICE_GUID), None, 0)
    if required_len.value == 0:
        return []
    buf = ctypes.create_unicode_buffer(required_len.value)
    rc = cfgmgr.CM_Get_Device_Interface_ListW(ctypes.byref(USB_DEVICE_GUID), None, buf, required_len.value, 0)
    out = []
    s = buf[:]
    for item in s.split("\x00"):
        if item:
            out.append("\\\\?\\" + item.lstrip("\\?"))
    # Fallback: filter registry known symbolic names
    return out


def open_winusb_device(serial_substr=None):
    paths = set()
    guids = [
        "{f72fe0d4-cbcb-407d-8814-9ed673d0dd6b}",
        "{dee824ef-729b-4a0e-9c14-b7117d33a817}",
        "{88bae032-5a81-49f0-bc3d-a4ff138216d6}",
        "{a5dcbf10-6530-11d2-901f-00c04fb951ed}",
    ]
    DIGCF_PRESENT = 0x2
    DIGCF_DEVICEINTERFACE = 0x10
    for gstr in guids:
        guid = make_guid(gstr)
        hinfo = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
        if not hinfo or hinfo == INVALID_HANDLE_VALUE:
            continue
        idx = 0
        while True:
            ddata = SP_DEVICE_INTERFACE_DATA()
            ddata.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not setupapi.SetupDiEnumDeviceInterfaces(wintypes.HANDLE(hinfo), None, ctypes.byref(guid), idx, ctypes.byref(ddata)):
                break
            idx += 1
            needed = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(wintypes.HANDLE(hinfo), ctypes.byref(ddata), None, 0, ctypes.byref(needed), None)
            if needed.value == 0:
                continue
            buf = ctypes.create_string_buffer(needed.value)
            struct.pack_into("I", buf, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
            if setupapi.SetupDiGetDeviceInterfaceDetailW(wintypes.HANDLE(hinfo), ctypes.byref(ddata), buf, needed.value, ctypes.byref(needed), None):
                path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                if serial_substr and serial_substr.lower() not in path.lower():
                    continue
                if not serial_substr and "0123456789abcdef" not in path.lower():
                    continue
                paths.add(path)
        setupapi.SetupDiDestroyDeviceInfoList(wintypes.HANDLE(hinfo))

    # Try ADB GUID first, then other GUIDs
    ordered = sorted(paths, key=lambda p: ("f72fe0d4" not in p, len(p)))
    for path in ordered:
        h = k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
                            FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, 0x40000000, None)
        if h == INVALID_HANDLE_VALUE or h is None:
            continue
        wh = wintypes.HANDLE()
        if not wusb.WinUsb_Initialize(wintypes.HANDLE(h), ctypes.byref(wh)):
            k32.CloseHandle(wintypes.HANDLE(h))
            continue
        # Verify this device speaks ADB (endpoints 0x01/0x81 or 0x02/0x82 bulk)
        ep_in, ep_out = find_bulk_eps(h, wh)
        if ep_in is None:
            wusb.WinUsb_Free(wh)
            k32.CloseHandle(wintypes.HANDLE(h))
            continue
        return WinUsbAdb(h, wh, ep_in, ep_out, path)
    return None


def find_bulk_eps(h, wh):
    # Query interface descriptor via IOCTL_USB_GET_DESCRIPTOR_FROM_NODE_CONNECTION not needed;
    # read endpoints via WinUsb_QueryPipe for interface 0 alt 0, checking candidate pipe IDs.
    eps = []
    for pipe_id in range(1, 16):
        for _ in range(2):
            pass
    # Use WinUsb_QueryInterfaceSettings + WinUsb_QueryPipe
    class USB_INTERFACE_DESCRIPTOR(ctypes.Structure):
        _fields_ = [("bLength", ctypes.c_ubyte), ("bDescriptorType", ctypes.c_ubyte),
                    ("bInterfaceNumber", ctypes.c_ubyte), ("bAlternateSetting", ctypes.c_ubyte),
                    ("bNumEndpoints", ctypes.c_ubyte), ("bInterfaceClass", ctypes.c_ubyte),
                    ("bInterfaceSubClass", ctypes.c_ubyte), ("bInterfaceProtocol", ctypes.c_ubyte),
                    ("iInterface", ctypes.c_ubyte)]
    desc = USB_INTERFACE_DESCRIPTOR()
    if not wusb.WinUsb_QueryInterfaceSettings(wh, 0, ctypes.byref(desc)):
        return None, None
    ep_in, ep_out = None, None
    for idx in range(desc.bNumEndpoints):
        pipe = WINUSB_PIPE_INFORMATION()
        if wusb.WinUsb_QueryPipe(wh, 0, idx, ctypes.byref(pipe)):
            if pipe.PipeType == 2:  # UsbdPipeTypeBulk
                if pipe.PipeId & 0x80:
                    ep_in = pipe.PipeId
                else:
                    ep_out = pipe.PipeId
    return ep_in, ep_out


def adb_hdr(cmd, arg0=0, arg1=0, payload=b""):
    crc = sum(payload) & 0xffffffff
    magic = cmd ^ 0xffffffff
    return struct.pack("<6I", cmd, arg0, arg1, len(payload), crc, magic) + payload


class WinUsbAdb:
    def __init__(self, h, wh, ep_in, ep_out, path):
        self.h = wintypes.HANDLE(h)
        self.wh = wh
        self.ep_in = ctypes.c_ubyte(ep_in)
        self.ep_out = ctypes.c_ubyte(ep_out)
        self.path = path
        self.local_id = 1
        self.remote_id = None
        # Larger timeout on IN
        t = wintypes.ULONG(2000)
        wusb.WinUsb_SetPipePolicy(self.wh, self.ep_in, 3, 4, ctypes.byref(t))  # PIPE_TRANSFER_TIMEOUT

    def write(self, data):
        written = wintypes.ULONG(0)
        off = 0
        while off < len(data):
            buf = ctypes.create_string_buffer(data[off:off + 16384])
            n = min(16384, len(data) - off)
            ok = wusb.WinUsb_WritePipe(self.wh, self.ep_out, buf, n, ctypes.byref(written), None)
            if not ok or written.value == 0:
                raise IOError(f"WritePipe failed err={k32.GetLastError()}")
            off += written.value

    def read(self, size, timeout_ms=2000):
        t = wintypes.ULONG(timeout_ms)
        wusb.WinUsb_SetPipePolicy(self.wh, self.ep_in, 3, 4, ctypes.byref(t))
        buf = ctypes.create_string_buffer(size)
        read_n = wintypes.ULONG(0)
        ok = wusb.WinUsb_ReadPipe(self.wh, self.ep_in, buf, size, ctypes.byref(read_n), None)
        if not ok:
            err = k32.GetLastError()
            if err in (995, 109, 1167, 121, 995):  # timeout/op_aborted/device_not_connected
                return b""
            raise IOError(f"ReadPipe failed err={err}")
        return buf.raw[:read_n.value]

    def read_pkt(self, timeout_ms=2000):
        hdr = b""
        t_end = time.time() + timeout_ms / 1000.0
        while len(hdr) < 24:
            rem_ms = max(50, int((t_end - time.time()) * 1000))
            if time.time() > t_end:
                return None, None
            chunk = self.read(24 - len(hdr), rem_ms)
            if chunk:
                hdr += chunk
        cmd, a0, a1, length, crc, magic = struct.unpack("<6I", hdr)
        payload = b""
        while len(payload) < length:
            chunk = self.read(length - len(payload), timeout_ms)
            if not chunk:
                raise IOError("short usb read")
            payload += chunk
        return (cmd, a0, a1), payload

    def connect(self, timeout_s=10):
        self.write(adb_hdr(0x4e584e43, 0x01000000, 1048576, b"host::features=shell_v2,cmd\x00"))
        end = time.time() + timeout_s
        while time.time() < end:
            hdr, pay = self.read_pkt(1500)
            if hdr is None:
                continue
            cmd, a0, a1 = hdr
            if cmd == 0x4e584e43:  # CNXN
                return pay.decode("utf-8", "replace")
            if cmd == 0x4e455344:  # AUTH -> token
                raise RuntimeError("ADB auth required")
            if cmd == 0x45534c43:
                raise RuntimeError("CLSE from device")
        raise TimeoutError("connect timeout")

    def shell(self, cmd_str, timeout=60):
        lid = self.local_id
        self.local_id += 1
        # use shell: service (ADB shell v1, no pty)
        self.write(adb_hdr(0x4e45504f, lid, 0, f"shell:{cmd_str}\x00".encode()))
        out = bytearray()
        rid = self.remote_id
        end = time.time() + timeout
        while time.time() < end:
            hdr, pay = self.read_pkt(2000)
            if hdr is None:
                if rid is not None:
                    # keep waiting for more data until timeout
                    continue
                continue
            cmd, a0, a1 = hdr
            if cmd == 0x59414b4f:  # OKAY
                if rid is None:
                    rid = a0
                    self.remote_id = rid
            elif cmd == 0x45525457:  # WRTE
                out.extend(pay)
                self.write(adb_hdr(0x59414b4f, lid, a0))
            elif cmd == 0x45534c43:  # CLSE
                self.write(adb_hdr(0x45534c43, lid, a0))
                break
        return bytes(out)

    def pull(self, remote, local, timeout=60):
        """Use `cat` over shell to pull binary (simple and reliable for small/medium files)."""
        data = self.shell(f"cat {remote}", timeout=timeout)
        with open(local, "wb") as f:
            f.write(data)
        return len(data)

    def close(self):
        try:
            wusb.WinUsb_Free(self.wh)
            k32.CloseHandle(self.h)
        except Exception:
            pass


if __name__ == "__main__":
    d = open_winusb_device("0123456789abcdef")
    if not d:
        print("No WinUSB device found")
        sys.exit(1)
    print("Opened:", d.path, "ep_in=0x%x ep_out=0x%x" % (d.ep_in.value, d.ep_out.value))
    try:
        banner = d.connect()
        print("Banner:", banner)
        cmd = " ".join(sys.argv[1:]) or "id"
        out = d.shell(cmd)
        sys.stdout.buffer.write(out)
    finally:
        d.close()
