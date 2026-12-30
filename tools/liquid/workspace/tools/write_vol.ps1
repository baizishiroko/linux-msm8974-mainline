<#
Write a raw ext4 seed onto one eMMC partition of the msm8974 through that
partition's *volume* handle rather than \\.\PhysicalDriveN.

The 9025 mass-storage driver on this phone exposes per-partition volumes but
rejects raw writes to the whole disk with ERROR_INVALID_FUNCTION (1). Writes
addressed at a volume handle are accepted, so this path is used to seed
partitions that currently hold no recognisable filesystem.

Writes are relative to the start of the partition.
#>

param(
    [Parameter(Mandatory = $true)][int]    $DiskNumber,
    [Parameter(Mandatory = $true)][int]    $PartitionNumber,
    [Parameter(Mandatory = $true)][string] $Source,
    [int]    $ChunkSize = 4MB,
    [long]   $SkipBytes = 0
)

$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class RawVol {
    public const uint GENERIC_READ  = 0x80000000;
    public const uint GENERIC_WRITE = 0x40000000;
    public const uint FILE_SHARE_READ  = 0x00000001;
    public const uint FILE_SHARE_WRITE = 0x00000002;
    public const uint OPEN_EXISTING = 3;
    public const uint FSCTL_LOCK_VOLUME     = 0x00090018;
    public const uint FSCTL_DISMOUNT_VOLUME = 0x00090020;

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern IntPtr CreateFileW(string name, uint access, uint share,
                                            IntPtr sec, uint disp, uint flags, IntPtr tmpl);
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool DeviceIoControl(IntPtr h, uint code, IntPtr ib, uint isz,
                                              IntPtr ob, uint osz, out uint ret, IntPtr ov);
    public static bool Valid(IntPtr h) { return h != IntPtr.Zero && h.ToInt64() != -1L; }
}
'@

$part = Get-Partition -DiskNumber $DiskNumber -PartitionNumber $PartitionNumber
$volPath = $null
foreach ($a in $part.AccessPaths) {
    if ($a -match '^\\\\\?\\Volume\{[0-9a-fA-F\-]+\}\\?$') {
        $guid = [regex]::Match($a, '\{[0-9a-fA-F\-]+\}').Value
        $volPath = '\\.\Volume' + $guid
    }
}
if (-not $volPath) {
    # A partition with no mounted volume still has a harddisk-volume device name.
    $volPath = '\\.\Harddisk{0}Partition{1}' -f $DiskNumber, $PartitionNumber
}
Write-Host ("target: {0}  (part {1} size {2})" -f $volPath, $PartitionNumber, $part.Size)

$h = [RawVol]::CreateFileW($volPath,
        ([RawVol]::GENERIC_READ -bor [RawVol]::GENERIC_WRITE),
        ([RawVol]::FILE_SHARE_READ -bor [RawVol]::FILE_SHARE_WRITE),
        [IntPtr]::Zero, [RawVol]::OPEN_EXISTING, 0, [IntPtr]::Zero)
if (-not [RawVol]::Valid($h)) {
    throw ("cannot open {0} (win32 {1})" -f $volPath, [Runtime.InteropServices.Marshal]::GetLastWin32Error())
}

$ret = 0
[void][RawVol]::DeviceIoControl($h, [RawVol]::FSCTL_LOCK_VOLUME,
                                [IntPtr]::Zero, 0, [IntPtr]::Zero, 0, [ref]$ret, [IntPtr]::Zero)
[void][RawVol]::DeviceIoControl($h, [RawVol]::FSCTL_DISMOUNT_VOLUME,
                                [IntPtr]::Zero, 0, [IntPtr]::Zero, 0, [ref]$ret, [IntPtr]::Zero)

$stream = New-Object System.IO.FileStream(
    (New-Object Microsoft.Win32.SafeHandles.SafeFileHandle($h, $false)),
    [System.IO.FileAccess]::ReadWrite)

$total = (Get-Item $Source).Length
$written = 0
$buf = New-Object byte[] $ChunkSize
$src = [System.IO.File]::OpenRead($Source)
try {
    if ($SkipBytes) { $null = $src.Seek($SkipBytes, 'Begin') }
    $stream.Position = 0
    while ($written -lt ($total - $SkipBytes)) {
        $want = [Math]::Min($ChunkSize, ($total - $SkipBytes) - $written)
        $got = $src.Read($buf, 0, $want)
        if ($got -le 0) { break }
        $stream.Write($buf, 0, $got)
        $written += $got
    }
    $stream.Flush()
} finally {
    $src.Dispose()
}
Write-Host ("wrote {0} bytes" -f $written)

if ($SkipBytes -eq 0) {
    $stream.Position = 1024
    $sb = New-Object byte[] 2048
    $null = $stream.Read($sb, 0, 2048)
    $magic = [BitConverter]::ToUInt16($sb, 0x38)
    $blocks = [BitConverter]::ToUInt32($sb, 0x04)
    $log = [BitConverter]::ToUInt32($sb, 0x18)
    $label = [Text.Encoding]::ASCII.GetString($sb, 0x78, 16).Trim([char]0)
    Write-Host ("superblock magic=0x{0:X4} blocks={1} log_block_size={2} label='{3}'" -f `
        $magic, $blocks, $log, $label)
}

$stream.Dispose()
