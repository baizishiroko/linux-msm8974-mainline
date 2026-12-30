#!/usr/bin/env python3
"""Bind signed Google androidwinusb INF (oem3.inf) to LIQUID rescue ADB device via SetupAPI."""
import os
import ctypes
import time
from ctypes import wintypes

sapi = ctypes.WinDLL("setupapi", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

setupapi = sapi
setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
setupapi.SetupDiEnumDeviceInfo.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiSetDeviceRegistryPropertyW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
setupapi.SetupDiBuildDriverInfoList.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
setupapi.SetupDiEnumDriverInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiGetDriverInfoDetailW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
setupapi.SetupDiSetSelectedDriverW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p]
setupapi.SetupDiSetSelectedDevice.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
setupapi.SetupDiCallClassInstaller.argtypes = [wintypes.DWORD, wintypes.HANDLE, ctypes.c_void_p]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", ctypes.c_byte * 16),
                ("DevInst", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]


class SP_DRVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("DriverType", wintypes.DWORD),
                ("Reserved", ctypes.c_ulonglong * 2),  # padding aligned
                ("DriverDescription", wintypes.WCHAR * 256),
                ("MfgName", wintypes.WCHAR * 256),
                ("ProviderName", wintypes.WCHAR * 256),
                ("DriverDate", ctypes.c_byte * 16),
                ("DriverVersion", ctypes.c_ulonglong)]


# Use raw buffer for SP_DRVINFO_DETAIL_DATA to avoid struct alignment mistakes
SPDRP_HARDWAREID = 1
SPDRP_COMPATIBLEIDS = 2
DIF_PROPERTYCHANGE = 0x17
DIF_SELECTDEVICE = 0x1A
DIF_INSTALLDEVICE = 0x2
SPDSL_FLAG_HARDWAREINFO = 1


def main():
    target_sub = os.environ["LIQUID_USB_INSTANCE"].upper()
    hinfo = setupapi.SetupDiGetClassDevsW(None, None, None, 0x2 | 0x4)  # DIGCF_PRESENT | DIGCF_ALLCLASSES
    if not hinfo or hinfo == -1:
        print("SetupDiGetClassDevs failed", ctypes.get_last_error())
        return
    di = SP_DEVINFO_DATA()
    di.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
    idx = 0
    found = None
    while True:
        if not setupapi.SetupDiEnumDeviceInfo(hinfo, idx, ctypes.byref(di)):
            break
        idx += 1
        buf = ctypes.create_unicode_buffer(512)
        if setupapi.SetupDiGetDeviceInstanceIdW(hinfo, ctypes.byref(di), buf, 512, None):
            if buf.value.upper() == target_sub:
                found = SP_DEVINFO_DATA()
                ctypes.memmove(ctypes.byref(found), ctypes.byref(di), ctypes.sizeof(di))
                print("Found target devnode:", buf.value)
                break
    if not found:
        print("Target device not present")
        setupapi.SetupDiDestroyDeviceInfoList(hinfo)
        return

    # Backup existing HardwareID
    hbuf = ctypes.create_unicode_buffer(2048)
    sz = wintypes.DWORD(0)
    if setupapi.SetupDiGetDeviceRegistryPropertyW(hinfo, ctypes.byref(found), SPDRP_HARDWAREID, hbuf, 4096, ctypes.byref(sz)):
        raw = bytes(ctypes.string_at(hbuf, sz.value))
        print("Current HardwareID:", raw.decode("utf-16-le", "ignore").replace("\x00", " | "))
        open(r"G:\msm8974\tools\upgrade612\backup_hwid_d002.bin", "wb").write(raw)

    # Prepend a HardwareID that exists in signed oem3.inf: USB\VID_18D1&PID_4EE7 (still passes raw WinUSB bulk)
    # Even better: keep original compatible IDs as well.
    new_hw = "USB\\VID_18D1&PID_4EE7&REV_0232\x00USB\\VID_18D1&PID_D002&REV_0232\x00USB\\VID_18D1&PID_D002\x00\x00"
    ok = setupapi.SetupDiSetDeviceRegistryPropertyW(hinfo, ctypes.byref(found), SPDRP_HARDWAREID, new_hw.encode("utf-16-le"), len(new_hw) * 2)
    print("Set HardwareID:", ok, ctypes.get_last_error())

    # Remove from device and reinstall so PnP picks oem3.inf for new HardwareID
    DIF_REMOVE = 0x0A
    ok = setupapi.SetupDiCallClassInstaller(DIF_REMOVE, hinfo, ctypes.byref(found))
    print("DIF_REMOVE:", ok, ctypes.get_last_error())
    time.sleep(2)
    setupapi.SetupDiDestroyDeviceInfoList(hinfo)

    # Re-scan bus
    import subprocess
    r = subprocess.run(["pnputil", "/scan-devices", "/instanceid", target_sub], capture_output=True, text=True)
    print("scan:", r.returncode, r.stdout.strip())
    # Fallback full rescan if not enumerated
    time.sleep(4)
    subprocess.run(["pnputil", "/scan-devices"], capture_output=True, timeout=30)
    time.sleep(5)


if __name__ == "__main__":
    main()
