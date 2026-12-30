param(
    [Parameter(Mandatory = $true)][string]$Serial,
    [Parameter(Mandatory = $true)][string]$OutDir,
    [int]$TimeoutSeconds = 150,
    [int]$IntervalMs = 1000
)

$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$logPath = Join-Path $OutDir 'capture.log'
$readyPath = Join-Path $OutDir 'capture.ready'

function Write-CaptureLog {
    param([string]$Message)
    $line = '{0:yyyy-MM-dd HH:mm:ss.fff} {1}' -f (Get-Date), $Message
    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8
    Write-Output $line
}

function Invoke-AdbShellText {
    param([string]$Command)
    $output = & adb -s $Serial shell $Command 2>&1
    return (($output | Out-String).TrimEnd())
}

function Stop-CaptureStreams {
    foreach ($process in $script:streams) {
        if ($null -ne $process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
    $script:streams = @()
}

function Start-AdbStream {
    param(
        [string]$Name,
        [string]$RemoteCommand
    )
    $stdout = Join-Path $OutDir "$Name.txt"
    $stderr = Join-Path $OutDir "$Name.err.txt"
    $arguments = @('-s', $Serial, 'shell', $RemoteCommand)
    $process = Start-Process -FilePath 'adb.exe' -ArgumentList $arguments -RedirectStandardOutput $stdout -RedirectStandardError $stderr -WindowStyle Hidden -PassThru
    $script:streams += $process
    return $process
}

function Get-ResetEvidence {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) {
        return @()
    }
    return @($Text -split '\r?\n' | Where-Object {
        $_ -match '(?i)PMIC@SID0|Power-on reason|Power-off reason|Restart sequence requested|Going down for restart|watchdog|panic|reset|msm_pm_enter|lpm|retention'
    })
}

function Save-ResetEvidence {
    param(
        [string]$Text,
        [string]$Path
    )
    $evidence = Get-ResetEvidence $Text
    Set-Content -LiteralPath $Path -Value ($evidence -join "`n") -Encoding UTF8
}

$script:streams = @()
$seenOnline = $false
$firstOnline = $true
$session = 0
$cycle = 0
$lastBootId = ''
$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$sampleCommand = 'echo boot_id=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null); echo uptime=$(cat /proc/uptime 2>/dev/null); echo boot_completed=$(getprop sys.boot_completed); echo usb_config=$(getprop sys.usb.config); echo usb_state=$(getprop sys.usb.state); echo persist_usb_config=$(getprop persist.sys.usb.config); echo post_boot=$(getprop init.svc.qcom-post-boot); echo mpdecision=$(getprop init.svc.mpdecision); echo sensors=$(getprop init.svc.sensors); echo adsprpcd=$(getprop init.svc.adsprpcd); echo charger_monitor=$(getprop init.svc.charger_monitor); echo thermal_engine=$(getprop init.svc.thermal-engine); echo bootanim=$(getprop init.svc.bootanim); echo cpu_online=$(cat /sys/devices/system/cpu/online 2>/dev/null); for c in 0 1 2 3; do echo cpu${c}_online=$(cat /sys/devices/system/cpu/cpu${c}/online 2>/dev/null); done; for p in /sys/class/power_supply/battery/capacity /sys/class/power_supply/battery/status /sys/class/power_supply/battery/voltage_now /sys/class/power_supply/battery/current_now /sys/class/power_supply/battery/present /sys/class/power_supply/battery/charge_now /sys/class/power_supply/battery/charge_full /sys/class/power_supply/usb/online /sys/class/power_supply/usb/present /sys/class/power_supply/dc/online /sys/class/power_supply/dc/present /sys/module/msm_pm/modes/cpu0/power_collapse/suspend_enabled /sys/module/msm_pm/modes/cpu0/power_collapse/idle_enabled /sys/module/msm_pm/modes/cpu0/retention/suspend_enabled /sys/module/msm_pm/modes/cpu0/retention/idle_enabled /sys/module/lpm_levels/enable_low_power/l2 /sys/module/pm_8x60/modes/cpu0/power_collapse/suspend_enabled /sys/module/pm_8x60/modes/cpu0/retention/suspend_enabled /sys/module/lpm_resources/enable_low_power/l2; do echo "$p=$(cat "$p" 2>/dev/null)"; done'

Set-Content -LiteralPath $readyPath -Value (Get-Date -Format o) -Encoding UTF8
Write-CaptureLog "CAPTURE_START serial=$Serial timeout=${TimeoutSeconds}s"

try {
    while ((Get-Date) -lt $deadline) {
        $state = ((& adb -s $Serial get-state 2>&1 | Out-String).Trim())

        if ($state -eq 'device') {
            $justConnected = $false
            if (-not $seenOnline) {
                $seenOnline = $true
                $justConnected = $true
                $firstOnline = $true
                $session++
                $cycle = 0
                Write-CaptureLog "ADB_ONLINE session=$session"
            }

            $cycle++
            $sample = Invoke-AdbShellText $sampleCommand
            $sampleLines = @($sample -split '\r?\n')
            $bootIdLine = $sampleLines | Where-Object { $_ -match '^boot_id=' } | Select-Object -First 1
            $uptimeLine = $sampleLines | Where-Object { $_ -match '^uptime=' } | Select-Object -First 1
            $bootId = if ($bootIdLine) { ($bootIdLine -replace '^boot_id=', '').Trim() } else { '' }
            $uptime = if ($uptimeLine) { ($uptimeLine -replace '^uptime=', '').Trim() } else { '' }

            if ($bootId -notmatch '^[0-9a-fA-F-]{36}$') {
                Write-CaptureLog "SAMPLE_INVALID session=$session cycle=$cycle boot_id='$bootId' uptime='$uptime' sample=$($sample -replace '\r?\n', ' | ')"
                Start-Sleep -Milliseconds $IntervalMs
                continue
            }

            $bootChanged = $lastBootId -and ($bootId -ne $lastBootId)
            if ($bootChanged) {
                Write-CaptureLog "BOOT_ID_CHANGED old=$lastBootId new=$bootId just_connected=$justConnected"
                if (-not $justConnected) {
                    Stop-CaptureStreams
                    $session++
                    $cycle = 1
                    $firstOnline = $true
                }
            }
            $lastBootId = $bootId

            Write-CaptureLog "ONLINE session=$session cycle=$cycle $($sample -replace '\r?\n', ' | ')"

            if ($firstOnline) {
                $prefix = 's{0:00}' -f $session
                $version = Invoke-AdbShellText 'cat /proc/version'
                $dmesgText = Invoke-AdbShellText 'su 0 dmesg'
                $lastKmsgText = Invoke-AdbShellText 'su 0 cat /proc/last_kmsg 2>&1'
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_version.txt") -Value $version -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_props.txt") -Value $sample -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_state.txt") -Value $sample -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_cmdline.txt") -Value (Invoke-AdbShellText 'su 0 cat /proc/cmdline') -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_id_devices.txt") -Value (Invoke-AdbShellText 'id; ls -l /dev/sensors /dev/adsprpc-smd 2>&1') -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_ps.txt") -Value (Invoke-AdbShellText 'su 0 ps') -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_dmesg.txt") -Value $dmesgText -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_last_kmsg.txt") -Value $lastKmsgText -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_lowpower.txt") -Value (Invoke-AdbShellText 'ls -lR /sys/module/msm_pm /sys/module/lpm_levels /sys/module/pm_8x60 /sys/module/lpm_resources 2>&1') -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_logcat_main.txt") -Value (Invoke-AdbShellText 'su 0 logcat -d -v threadtime -b main') -Encoding UTF8
                Set-Content -LiteralPath (Join-Path $OutDir "$prefix-first_logcat_system.txt") -Value (Invoke-AdbShellText 'su 0 logcat -d -v threadtime -b system') -Encoding UTF8
                Save-ResetEvidence $dmesgText (Join-Path $OutDir "$prefix-first_dmesg_evidence.txt")
                Save-ResetEvidence $lastKmsgText (Join-Path $OutDir "$prefix-first_last_kmsg_evidence.txt")

                Start-AdbStream "$prefix-kmsg_stream" 'su 0 cat /proc/kmsg' | Out-Null
                foreach ($buffer in @('main', 'system', 'events')) {
                    Start-AdbStream "$prefix-logcat_${buffer}_stream" "su 0 logcat -v threadtime -b $buffer" | Out-Null
                }
                $firstOnline = $false
            }

            if ($cycle -le 3 -or ($cycle % 5) -eq 0) {
                $prefix = 's{0:00}' -f $session
                $dmesgText = Invoke-AdbShellText 'su 0 dmesg'
                Set-Content -LiteralPath (Join-Path $OutDir ("$prefix-dmesg_{0:000}.txt" -f $cycle)) -Value $dmesgText -Encoding UTF8
                Save-ResetEvidence $dmesgText (Join-Path $OutDir "$prefix-dmesg_evidence.txt")
            }
        }
        elseif ($seenOnline) {
            Write-CaptureLog "ADB_DISCONNECT state=$state"
            Stop-CaptureStreams
            $seenOnline = $false
            $firstOnline = $true
            $cycle = 0
        }

        Start-Sleep -Milliseconds $IntervalMs
    }
}
finally {
    Stop-CaptureStreams
    Write-CaptureLog 'CAPTURE_END'
}
