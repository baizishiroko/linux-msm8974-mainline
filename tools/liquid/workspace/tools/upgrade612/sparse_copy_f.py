import ctypes
import time
from ctypes import wintypes

src_path = r'D:\Ubuntu-F\ext4.vhdx'
dst_dir = r'F:\Ubuntu-LQ'
dst_path = dst_dir + r'\ext4.vhdx'

import os
os.makedirs(dst_dir, exist_ok=True)

k32 = ctypes.windll.kernel32
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_ALL = 0x7
OPEN_EXISTING = 3
CREATE_NEW = 1
CREATE_ALWAYS = 2
FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
FSCTL_SET_SPARSE = 0x000900C4


class LARGE_INTEGER(ctypes.Union):
    _fields_ = [('u', wintypes.ULARGE_INTEGER), ('QuadPart', ctypes.c_longlong)]


src = k32.CreateFileW(src_path, GENERIC_READ, FILE_SHARE_ALL, None, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, None)
assert src not in (0, -1, 0xFFFFFFFFFFFFFFFF), 'open src failed ' + str(k32.GetLastError())
dst = k32.CreateFileW(dst_path, GENERIC_WRITE | GENERIC_READ, 0, None, CREATE_ALWAYS, FILE_FLAG_SEQUENTIAL_SCAN, None)
assert dst not in (0, -1, 0xFFFFFFFFFFFFFFFF), 'open dst failed ' + str(k32.GetLastError())

ret = wintypes.DWORD(0)
k32.DeviceIoControl(wintypes.HANDLE(dst), FSCTL_SET_SPARSE, None, 0, None, 0, ctypes.byref(ret), None)

k32.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(LARGE_INTEGER)]
size_li = LARGE_INTEGER()
k32.GetFileSizeEx(wintypes.HANDLE(src), ctypes.byref(size_li))
total = size_li.QuadPart

k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, ctypes.c_void_p, wintypes.DWORD]
k32.SetFilePointerEx.restype = wintypes.BOOL

CHUNK = 16 * 1024 * 1024
buf = (ctypes.c_ubyte * CHUNK)()
pos = 0
written = 0
t0 = time.monotonic()
last = t0

while pos < total:
    to_read = min(CHUNK, total - pos)
    n_b = wintypes.DWORD(0)
    ok = k32.ReadFile(wintypes.HANDLE(src), buf, to_read, ctypes.byref(n_b), None)
    n = n_b.value
    if not ok or n == 0:
        raise RuntimeError(f'read fail at {pos}, err={k32.GetLastError()}, n={n}')
    chunk = bytes(buf[:n])
    if not chunk.strip(b'\x00'):
        k32.SetFilePointerEx(wintypes.HANDLE(dst), n, None, 1)
    else:
        wb = wintypes.DWORD(0)
        ok = k32.WriteFile(wintypes.HANDLE(dst), buf, n, ctypes.byref(wb), None)
        if not ok or wb.value != n:
            raise RuntimeError(f'write fail at {pos}, err={k32.GetLastError()}')
        written += n
    pos += n
    now = time.monotonic()
    if now - last >= 10:
        pct = pos * 100.0 / total
        spd = pos / (now - t0) / (1 << 20)
        print(f'{pct:.1f}% ({pos>>30}/{total>>30}GB), {spd:.0f} MB/s, written={written>>30}GB', flush=True)
        last = now

k32.SetEndOfFile(wintypes.HANDLE(dst))
k32.FlushFileBuffers(wintypes.HANDLE(dst))
k32.CloseHandle(wintypes.HANDLE(src))
k32.CloseHandle(wintypes.HANDLE(dst))
print(f'COPY_DONE in {time.monotonic()-t0:.1f}s, written={written/(1<<30):.2f}GB', flush=True)
