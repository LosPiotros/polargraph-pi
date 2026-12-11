# plotter-tools.ps1 - short PowerShell commands for the polargraph.
# Loaded from your PowerShell profile (see docs\setup-and-macros.md). Type plotter-help for the list.
# Nothing here opens the Uno's serial port: everything goes through SSH, the share or CNCjs.

$global:PolarPiHost   = 'pi@polargraph'
$global:PolarToolsDir = $PSScriptRoot
$global:PolarDir = Split-Path -Parent $PSScriptRoot
$global:PolarPiDir    = Join-Path $global:PolarDir 'pi'          # scripts that go to the Pi
$global:PolarDataDir  = Join-Path $global:PolarDir 'data'        # pi-check.txt and pi-backup copies (git ignores it)
$global:PolarShare    = '\\polargraph\gcode'

# Your own values (Pi address, data folder) go in $HOME\.plotter-local.ps1, outside this folder,
# so they never end up in git. Example:  $global:PolarPiHost = 'pi@192.168.1.50'
$polarLocalFile = Join-Path $HOME '.plotter-local.ps1'
if (Test-Path $polarLocalFile) { . $polarLocalFile }
Remove-Variable polarLocalFile
# pi-helper's status page (port 8001), from the Pi's name unless .plotter-local.ps1 sets it
if (-not $global:PolarStatusUrl) { $global:PolarStatusUrl = 'http://' + ($global:PolarPiHost -replace '^.*@', '') + ':8001' }

function plotter-help {
    Write-Host ''
    Write-Host 'Polargraph commands' -ForegroundColor Cyan
    Write-Host '  pi                  open SSH to the Pi (pi some-command runs one command)'
    Write-Host '  pi-check            run the Pi check, save pi-check.txt in the data folder'
    Write-Host '  pi-power            under-voltage now / since boot, CPU speed, temperature'
    Write-Host '  pi-logs [n]         last n log lines of CNCjs, grbl-notify and pi-helper (default 30)'
    Write-Host '  pi-reboot           reboot the Pi (asks first: park the pen at home)'
    Write-Host '  pi-backup           copy \\polargraph\gcode\backup to the data folder on this PC'
    Write-Host "  (data folder: $global:PolarDataDir)"
    Write-Host '  pi-settings         GRBL $$ as CNCjs has it, recent changes, last plots'
    Write-Host '  pi-plots [n]        last n plots from the plot history (default 15)'
    Write-Host '  pi-send file        copy a G-code file to the Pi, show its check and time estimate'
    Write-Host '  pi-install-helper   install or update pi-helper, the machine limits and grbl-notify on the Pi'
    Write-Host ''
}

function pi {
    if ($args.Count) { ssh $global:PolarPiHost ($args -join ' ') } else { ssh $global:PolarPiHost }
}

function pi-check {
    scp "$global:PolarPiDir\pi-check.sh" "$($global:PolarPiHost):~/"
    if ($LASTEXITCODE -ne 0) { Write-Host 'Could not copy pi-check.sh to the Pi.' -ForegroundColor Red; return }
    ssh -t $global:PolarPiHost 'bash ~/pi-check.sh'
    New-Item -ItemType Directory -Force $global:PolarDataDir | Out-Null
    scp "$($global:PolarPiHost):~/pi-check.txt" "$global:PolarDataDir\pi-check.txt"
    if ($LASTEXITCODE -eq 0) { Write-Host "Saved to $global:PolarDataDir\pi-check.txt" -ForegroundColor Green }
}

function pi-power {
    $out = ssh $global:PolarPiHost 'vcgencmd get_throttled; journalctl -k -b --no-pager | grep -ci undervoltage; vcgencmd measure_clock arm; vcgencmd measure_temp'
    if (-not $out -or @($out).Count -lt 4) { Write-Host 'Pi not reachable.' -ForegroundColor Red; return }
    $hex = ($out[0] -split '=')[1]
    $v = [Convert]::ToInt32($hex, 16)
    $mhz = [math]::Round([double](($out[2] -split '=')[1]) / 1e6)
    if ($v -band 0x1)     { Write-Host "  UNDER-VOLTAGE RIGHT NOW ($hex)" -ForegroundColor Red } else { Write-Host "  no under-voltage right now ($hex)" -ForegroundColor Green }
    if ($v -band 0x4)     { Write-Host '  CPU throttled right now' -ForegroundColor Yellow }
    if ($v -band 0x10000) { Write-Host '  under-voltage happened since boot' -ForegroundColor Yellow } else { Write-Host '  no under-voltage since boot' -ForegroundColor Green }
    Write-Host "  under-voltage log lines this boot: $($out[1])"
    Write-Host "  CPU $mhz MHz, $($out[3])"
}

function pi-logs {
    param([int]$Lines = 30)
    ssh $global:PolarPiHost "journalctl -u cncjs -u grbl-notify -u pi-helper -n $Lines --no-pager -o short"
}

function pi-reboot {
    $a = Read-Host 'Is the pen parked at home? Reboot the Pi now? (y/n)'
    if ($a -ne 'y') { Write-Host 'Cancelled.'; return }
    ssh -t $global:PolarPiHost 'sudo reboot'
    Write-Host 'Rebooting. Give it about a minute.'
}

function pi-backup {
    $src = Join-Path $global:PolarShare 'backup'
    $dst = Join-Path $global:PolarDataDir 'backup'
    if (-not (Test-Path $src)) { Write-Host "Cannot reach $src (Pi off or share not connected)." -ForegroundColor Red; return }
    New-Item -ItemType Directory -Force $dst | Out-Null
    Copy-Item (Join-Path $src '*') $dst -Recurse -Force
    Write-Host "Copied $src to $dst" -ForegroundColor Green
}

function pi-settings {
    ssh $global:PolarPiHost 'python3 ~/polargraph-tools/pi-helper.py --status'
}

function pi-plots {
    param([int]$Last = 15)
    $csv = Join-Path $global:PolarShare 'backup\plots.csv'
    if (-not (Test-Path $csv)) { Write-Host "No plot history yet ($csv)." -ForegroundColor Yellow; return }
    Import-Csv $csv | Select-Object -Last $Last | Format-Table start, duration, result, percent, pauses, file, note -AutoSize
}

function pi-send {
    # Copies one G-code file into the Pi's watch folder (the share), then asks pi-helper for its
    # check (firmware commands, drawing area) and time estimate. Starting the plot stays in CNCjs.
    param([Parameter(Mandatory)][string]$File)
    if (-not (Test-Path -LiteralPath $File -PathType Leaf)) { Write-Host "No such file: $File" -ForegroundColor Red; return }
    $src = Get-Item -LiteralPath $File
    if ($src.Extension -notin '.gcode', '.nc', '.ngc', '.gc', '.tap') { Write-Host "$($src.Name) is not a G-code file." -ForegroundColor Red; return }
    if (-not (Test-Path $global:PolarShare)) { Write-Host "Cannot reach $global:PolarShare (Pi off or share not connected)." -ForegroundColor Red; return }
    $dst = Join-Path $global:PolarShare $src.Name
    if (Test-Path -LiteralPath $dst) {
        $a = Read-Host "$($src.Name) is already on the Pi. Replace it? (y/n)"
        if ($a -ne 'y') { Write-Host 'Cancelled.'; return }
    }
    Copy-Item -LiteralPath $src.FullName $dst -Force
    $copy = Get-Item -LiteralPath $dst
    if ($copy.Length -ne $src.Length) { Write-Host 'The copy is incomplete; try again.' -ForegroundColor Red; return }
    $copy.LastWriteTime = Get-Date        # newest file: first on the status page
    Write-Host "Copied to $dst" -ForegroundColor Green
    $url = "$global:PolarStatusUrl/file.json?f=$([uri]::EscapeDataString($src.Name))"
    $info = $null
    foreach ($i in 1..10) {               # until pi-helper sees the whole file
        try { $info = Invoke-RestMethod $url -TimeoutSec 5 } catch { $info = $null }
        if ($info -and $info.kb -eq [math]::Round($src.Length / 1024)) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $info) { Write-Host "pi-helper did not answer ($global:PolarStatusUrl); check the file there later." -ForegroundColor Yellow; return }
    $t = [timespan]::FromSeconds([double]$info.est_s)
    $est = if (-not $info.est_s) { ' (no plot history for an estimate yet)' } elseif ($t.TotalHours -ge 1) { ' about {0} h {1:00} m' -f [math]::Floor($t.TotalHours), $t.Minutes } else { ' about {0} m' -f [math]::Max(1, $t.Minutes) }
    Write-Host "  $($info.lines) lines, $($info.path_m) m of path,$est"
    foreach ($e in $info.errors) { Write-Host "  DON'T PLOT: $e" -ForegroundColor Red }
    foreach ($w in $info.warnings) { Write-Host "  warning: $w" -ForegroundColor Yellow }
    if (-not $info.errors -and -not $info.warnings) { Write-Host '  check OK' -ForegroundColor Green }
    Write-Host "  Status page: $global:PolarStatusUrl/"
}

function pi-install-helper {
    # restarting the helper mid-plot ends that plot's row in the plot history early
    $a = Read-Host 'No plot running right now? Install and restart pi-helper and grbl-notify? (y/n)'
    if ($a -ne 'y') { Write-Host 'Cancelled.'; return }
    ssh $global:PolarPiHost 'mkdir -p ~/polargraph-tools ~/grbl-notify'
    $files = @("$global:PolarPiDir\pi-helper.py", "$global:PolarPiDir\pi-helper.service", "$global:PolarPiDir\cncrc-backup.sh", "$global:PolarPiDir\pi-files-backup.sh")
    # the firmware drawing area for the G-code check, taken from the TSP art tool's engine
    $limits = Join-Path $env:TEMP 'machine-limits.json'
    python "$global:PolarToolsDir\export-machine-limits.py" $limits
    if ($LASTEXITCODE -eq 0) { $files += $limits } else { Write-Host 'Machine limits not exported: the G-code check will only check commands.' -ForegroundColor Yellow }
    scp @files "$($global:PolarPiHost):~/polargraph-tools/"
    if ($LASTEXITCODE -ne 0) { Write-Host 'Could not copy the helper to the Pi.' -ForegroundColor Red; return }
    scp "$global:PolarDir\notifier\grbl-notify.js" "$($global:PolarPiHost):~/grbl-notify/"
    if ($LASTEXITCODE -ne 0) { Write-Host 'Could not copy grbl-notify.js to the Pi.' -ForegroundColor Red; return }
    ssh -t $global:PolarPiHost 'sudo install -m 644 ~/polargraph-tools/pi-helper.service /etc/systemd/system/pi-helper.service && sudo systemctl daemon-reload && sudo systemctl enable pi-helper && sudo systemctl restart pi-helper grbl-notify && sleep 3 && systemctl is-active pi-helper grbl-notify && journalctl -u pi-helper -u grbl-notify -n 8 --no-pager -o cat'
}
