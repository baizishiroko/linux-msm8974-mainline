<#
Write a raw ext4 seed image onto the userdata partition of the msm8974 eMMC
while the phone sits in 9025 mass-storage mode.

Windows refuses raw writes to \\.\PhysicalDriveN with ERROR_INVALID_FUNCTION
while any volume on that disk is mounted. The fix is the documented pattern:
lock and dismount every volume, keep those handles open, and only then write
through the physical drive handle.

Parameters default to the values measured on this device:
  disk 2, userdata offset 3690987520 (LBA 7208960)
#>

param(
    [int]    $DiskNumber = 2,
    [long]   $Offset     = 3690987520,
    [string] $Source     = 'F:\msm8974\out\fsimg\userdata_small.img',
    [int]    $ChunkSize  = 4MB
)

$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class RawVolume {
    public const uint GENERIC_READ  = 0x80000000;
    public const uint GENERIC_WRITE = 0x40000000;
    public const uint FILE_SHARE_READ  = 0x00000001;
    public const uint FILE_SHARE_WRITE = 0x00000002;
    public const uint OPEN_EXISTING = 3;

    public const uint FSCTL_LOCK_VOLUME     = 0x00090018;
    public const uint FSCTL_DISMOUNT_VOLUME = 0x00090020;

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern IntPtr CreateFileW(string name, uint access, uint share,
                                            IntPtr security, uint disposition,
                                            uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool DeviceIoControl(IntPtr handle, uint code,
                                              IntPtr inBuf, uint inSize,
                                              IntPtr outBuf, uint outSize,
                                              out uint returned, IntPtr overlapped);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr handle);

    public static IntPtr Open(string path, uint access, uint share) {
        return CreateFileW(path, access, share, IntPtr.Zero, OPEN_EXISTING, 0, IntPtr.Zero);
    }

    public static bool IsValid(IntPtr h) {
        return h != IntPtr.Zero && h.ToInt64() != -1L;
    }
}
'@

function Lock-AndDismount {
    # CreateFileW wants the raw device form: \\.\Volume{GUID} with no trailing
    # separator. Passing the \\?\Volume{GUID}\ form that WMI reports yields
    # ERROR_INVALID_PARAMETER (87), so normalise first.
    param([string] $Path)

    $raw = $Path
    if ($raw -match '^\\\\\?\\Volume\{[0-9a-fA-F\-]+\}\\?$') {
        $guid = [regex]::Match($raw, '\{[0-9a-fA-F\-]+\}').Value
        $raw = '\\.\Volume' + $guid
    } else {
        $raw = $raw.TrimEnd('\')
    }

    $h = [RawVolume]::Open($raw,
        ([RawVolume]::GENERIC_READ -bor [RawVolume]::GENERIC_WRITE),
        ([RawVolume]::FILE_SHARE_READ -bor [RawVolume]::FILE_SHARE_WRITE))
    if (-not [RawVolume]::IsValid($h)) {
        return @{ Path = $Path; Handle = [IntPtr]::Zero; Ok = $false; Why = "open failed ($([Runtime.InteropServices.Marshal]::GetLastWin32Error()))" }
    }

    $ret = 0
    $locked = [RawVolume]::DeviceIoControl($h, [RawVolume]::FSCTL_LOCK_VOLUME,
                                           [IntPtr]::Zero, 0, [IntPtr]::Zero, 0, [ref]$ret, [IntPtr]::Zero)
    $lockErr = [Runtime.InteropServices.Marshal]::GetLastWin32Error()

    $dismounted = [RawVolume]::DeviceIoControl($h, [RawVolume]::FSCTL_DISMOUNT_VOLUME,
                                               [IntPtr]::Zero, 0, [IntPtr]::Zero, 0, [ref]$ret, [IntPtr]::Zero)
    $dismountErr = [Runtime.InteropServices.Marshal]::GetLastWin32Error()

    return @{
        Path    = $raw
        Handle  = $h
        Ok      = ($locked -or $dismounted)
        Why     = ("lock={0}({1}) dismount={2}({3})" -f $locked, $lockErr, $dismounted, $dismountErr)
    }
}

# Snapshot the volumes before touching anything so the report is auditable.
$parts = Get-Partition -DiskNumber $DiskNumber
$paths = @()
foreach ($p in $parts) {
    foreach ($a in $p.AccessPaths) {
        if ($a -match '^\\\\\?\\Volume\{') { $paths += $a }
    }
}
Write-Host ("volumes on disk {0}: {1}" -f $DiskNumber, $paths.Count)

$held = @()
foreach ($path in $paths) {
    $r = Lock-AndDismount -Path $path
    Write-Host ("  {0} -> ok={1} {2}" -f $r.Path, $r.Ok, $r.Why)
    if ($r.Handle -ne [IntPtr]::Zero) { $held += $r.Handle }
}

try {
    $disk = [RawVolume]::Open(("\\.\PhysicalDrive{0}" -f $DiskNumber),
        ([RawVolume]::GENERIC_READ -bor [RawVolume]::GENERIC_WRITE),
        ([RawVolume]::FILE_SHARE_READ -bor [RawVolume]::FILE_SHARE_WRITE))
    if (-not [RawVolume]::IsValid($disk)) {
        throw "cannot open physical drive ($([Runtime.InteropServices.Marshal]::GetLastWin32Error()))"
    }
    $stream = New-Object System.IO.FileStream(
        (New-Object Microsoft.Win32.SafeHandles.SafeFileHandle($disk, $false)),
        [System.IO.FileAccess]::ReadWrite)

    $total = (Get-Item $Source).Length
    $written = 0
    $buf = New-Object byte[] $ChunkSize
    $src = [System.IO.File]::OpenRead($Source)
    try {
        $stream.Position = $Offset
        while ($written -lt $total) {
            $want = [Math]::Min($ChunkSize, $total - $written)
            $got = $src.Read($buf, 0, $want)
            if ($got -le 0) { break }
            $stream.Write($buf, 0, $got)
            $written += $got
        }
        $stream.Flush()
    } finally {
        $src.Dispose()
    }
    Write-Host ("wrote {0} bytes at offset {1}" -f $written, $Offset)

    # Read back the ext4 superblock: magic 0xEF53 lives at +0x38 in the
    # superblock, which itself starts 1024 bytes into the filesystem.
    $stream.Position = $Offset + 1024
    $sb = New-Object byte[] 2048
    $null = $stream.Read($sb, 0, 2048)
    $magic = [BitConverter]::ToUInt16($sb, 0x38)
    $blocksLo = [BitConverter]::ToUInt32($sb, 0x04)
    $logBlock = [BitConverter]::ToUInt32($sb, 0x18)
    $label = [Text.Encoding]::ASCII.GetString($sb, 0x78, 16).Trim([char]0)
    Write-Host ("superblock: magic=0x{0:X4} blocks={1} log_block_size={2} label='{3}'" -f `
        $magic, $blocksLo, $logBlock, $label)

    $stream.Dispose()
} finally {
    foreach ($h in $held) { [void][RawVolume]::CloseHandle($h) }
}
