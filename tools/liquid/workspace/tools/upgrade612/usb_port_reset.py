#!/usr/bin/env python3
"""Reset only the USB port to which LIQUID (0123456789ABCDEF) is connected (like unplug/replug)."""
import os
import ctypes
import struct
import time
from ctypes import wintypes

k32 = ctypes.windll.kernel32
cm = ctypes.windll.cfgmgr32
setupapi = ctypes.windll.setupapi

k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]

cm.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(wintypes.ULONG), wintypes.LPCWSTR, wintypes.ULONG]
cm.CM_Get_Parent.argtypes = [ctypes.POINTER(wintypes.ULONG), wintypes.ULONG, wintypes.ULONG]
cm.CM_Get_Device_IDW.argtypes = [wintypes.ULONG, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
cm.CM_Get_DevNode_Registry_PropertyW.argtypes = [wintypes.ULONG, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]

setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]


class GUID(ctypes.Structure):
    _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]


def make_guid(s):
    ps = s.strip("{}").split("-")
    g = GUID()
    g.d1 = int(ps[0], 16)
    g.d2 = int(ps[1], 16)
    g.d3 = int(ps[2], 16)
    b = bytes.fromhex(ps[3] + ps[4])
    for i in range(8):
        g.d4[i] = b[i]
    return g


class SP_DID(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", GUID), ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


def get_devinst(inst_id):
    dn = wintypes.ULONG(0)
    rc = cm.CM_Locate_DevNodeW(ctypes.byref(dn), inst_id, 0)
    return dn.value if rc == 0 else None


def get_device_id(dn):
    buf = ctypes.create_unicode_buffer(1024)
    rc = cm.CM_Get_Device_IDW(dn, buf, 1024, 0)
    return buf.value if rc == 0 else None


def get_location(dn):
    # CM_DRP_LOCATION_INFORMATION = 37? Or CM_DRP_ADDRESS = 28; fallback SPDRP_LOCATION_INFORMATION
    for prop in (28, 37, 36):
        v = wintypes.ULONG(0)
        sz = wintypes.ULONG(4)
        rc = cm.CM_Get_DevNode_Registry_PropertyW(dn, prop, None, ctypes.byref(v), ctypes.byref(sz), 0)
        if rc == 0 and v.value:
            print(f"  prop {prop} = {v.value}")
            return v.value
    # try reading LocationPaths (prop 36? location info is 37 in newer Windows: use SetupDi registry)
    return None


def list_interface_paths(guid_str):
    guid = make_guid(guid_str)
    hinfo = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x2 | 0x10)
    if not hinfo or hinfo == -1:
        return []
    out = []
    idx = 0
    while True:
        dd = SP_DID()
        dd.cbSize = ctypes.sizeof(SP_DID)
        if not setupapi.SetupDiEnumDeviceInterfaces(hinfo, None, ctypes.byref(guid), idx, ctypes.byref(dd)):
            break
        idx += 1
        need = wintypes.DWORD(0)
        setupapi.SetupDiGetDeviceInterfaceDetailW(hinfo, ctypes.byref(dd), None, 0, ctypes.byref(need), None)
        buf = ctypes.create_string_buffer(max(need.value, 16))
        struct.pack_into("I", buf, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
        if setupapi.SetupDiGetDeviceInterfaceDetailW(hinfo, ctypes.byref(dd), buf, len(buf), ctypes.byref(need), None):
            out.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    setupapi.SetupDiDestroyDeviceInfoList(hinfo)
    return out


def main():
    inst = os.environ["LIQUID_USB_INSTANCE"]
    dn = get_devinst(inst)
    print("target devinst:", dn)
    if not dn:
        print("target not currently enumerated")
        return
    pdn = wintypes.ULONG(0)
    cm.CM_Get_Parent(ctypes.byref(pdn), dn, 0)
    p_id = get_device_id(pdn.value)
    print("hub id:", p_id)
    # Hub port number via CM_DRP_ADDRESS? Let's read all integer props 0..40
    port_num = None
    for prop in range(25, 40):
        v = wintypes.ULONG(0)
        sz = wintypes.ULONG(4)
        rc = cm.CM_Get_DevNode_Registry_PropertyW(dn, prop, None, ctypes.byref(v), ctypes.byref(sz), 0)
        if rc == 0 and sz.value == 4 and v.value < 256:
            print(f"  integer prop {prop} = {v.value}")
    # Get location info string via SetupDi registry on devinfo? CM_Get_DevNode_Registry_PropertyW with prop 37 is string buffer
    for prop in (35, 36, 37, 38):
        buf = ctypes.create_unicode_buffer(512)
        sz = wintypes.ULONG(1024)
        rc = cm.CM_Get_DevNode_Registry_PropertyW(dn, prop, None, buf, ctypes.byref(sz), 0)
        if rc == 0 and buf.value:
            print(f"  str prop {prop} = {buf.value}")
            if "Port_#" in buf.value:
                # parse Port_#0003
                port_num = int(buf.value.split("Port_#")[1].split(".")[0])
    # also reg property CM_DRP_ADDRESS = 28 -> DWORD port
    v = wintypes.ULONG(0)
    sz = wintypes.ULONG(4)
    if cm.CM_Get_DevNode_Registry_PropertyW(dn, 28, None, ctypes.byref(v), ctypes.byref(sz), 0) == 0:
        port_num = v.value
    print("port_num:", port_num)

    # Find the hub's symbolic link: match device interface whose SP_DEVINFO_DATA DevInst == pdn.value
    hub_guids = [
        "{f18a0e88-c30c-11d0-8815-00a0c906bed8}",  # USB HUB
        "{3abf6f2d-71c4-462a-8a92-1e6861e6af27}",  # USB 3.0 HUB
    ]
    for hg in hub_guids:
        guid = make_guid(hg)
        hinfo = setupapi.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x2 | 0x10)
        if not hinfo or hinfo == -1:
            continue
        # For each interface, use SetupDiGetDeviceInterfaceDetailW's DeviceInfoData param to get DevInst
        idx = 0
        while True:
            dd = SP_DID()
            dd.cbSize = ctypes.sizeof(SP_DID)
            if not setupapi.SetupDiEnumDeviceInterfaces(hinfo, None, ctypes.byref(guid), idx, ctypes.byref(dd)):
                break
            idx += 1
            need = wintypes.DWORD(0)
            setupapi.SetupDiGetDeviceInterfaceDetailW(hinfo, ctypes.byref(dd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(max(need.value, 16))
            struct.pack_into("I", buf, 0, 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)

            # DeviceInfoData struct
            class SP_DEVINFO_DATA(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", GUID), ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]
            did = SP_DEVINFO_DATA()
            did.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if setupapi.SetupDiGetDeviceInterfaceDetailW(hinfo, ctypes.byref(dd), buf, len(buf), ctypes.byref(need), ctypes.byref(did)):
                if did.DevInst == pdn.value:
                    hpath = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                    print("opening hub:", hpath)
                    h = k32.CreateFileW(hpath, 0xC0000000, 3, None, 3, 0x40000000, None)
                    print("hub h:", h)
                    if h and h != -1:
                        params = (ctypes.c_ulong * 2)(port_num or 0, 0)
                        ret = wintypes.DWORD(0)
                        # IOCTL_USB_HUB_CYCLE_PORT = 0x220440
                        ok = k32.DeviceIoControl(h, 0x220440, params, 8, None, 0, ctypes.byref(ret), None)
                        print("CYCLE_PORT result:", ok, "err:", k32.GetLastError())
                        k32.CloseHandle(h)
        setupapi.SetupDiDestroyDeviceInfoList(hinfo)


if __name__ == "__main__":
    main()
