# plotter-tools.ps1 - short PowerShell commands for the polargraph.
# Loaded from your PowerShell profile (see tools\README-tools.md). Type plotter-help for the list.
# Nothing here opens the Uno's serial port: everything goes through SSH, the share or CNCjs.

$global:PolarPiHost   = 'pi@polargraph'
$global:PolarToolsDir = $PSScriptRoot
$global:PolarDir = Split-Path -Parent $PSScriptRoot
$global:PolarPiDir    = Join-Path $global:PolarDir 'pi'
$global:PolarShare    = '\\polargraph\gcode'

function plotter-help {
    Write-Host ''
    Write-Host 'Polargraph commands' -ForegroundColor Cyan
    Write-Host '  pi                  open SSH to the Pi (pi some-command runs one command)'
    Write-Host '  pi-check            run the Pi check, save pi\pi-check.txt'
    Write-Host '  pi-power            under-voltage now / since boot, CPU speed, temperature'
    Write-Host '  pi-logs [n]         last n log lines of CNCjs, grbl-notify and pi-helper (default 30)'
    Write-Host '  pi-reboot           reboot the Pi (asks first: park the pen at home)'
    Write-Host '  pi-backup           copy \\polargraph\gcode\backup to pi\backup on this PC'
    Write-Host '  pi-settings         GRBL $$ as CNCjs has it, recent changes, last plots'
    Write-Host '  pi-plots [n]        last n plots from the plot history (default 15)'
    Write-Host '  gcode-check [files] check G-code before plotting (no file: newest on the share)'
    Write-Host '  pi-install-helper   install or update the $$ backup + plot history service on the Pi'
    Write-Host ''
}

function pi {
    if ($args.Count) { ssh $global:PolarPiHost ($args -join ' ') } else { ssh $global:PolarPiHost }
}

function pi-check {
    scp "$global:PolarPiDir\pi-check.sh" "$($global:PolarPiHost):~/"
    if ($LASTEXITCODE -ne 0) { Write-Host 'Could not copy pi-check.sh to the Pi.' -ForegroundColor Red; return }
    ssh -t $global:PolarPiHost 'bash ~/pi-check.sh'
    scp "$($global:PolarPiHost):~/pi-check.txt" "$global:PolarPiDir\pi-check.txt"
    if ($LASTEXITCODE -eq 0) { Write-Host "Saved to $global:PolarPiDir\pi-check.txt" -ForegroundColor Green }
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
    $dst = Join-Path $global:PolarPiDir 'backup'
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

function gcode-check {
    $files = @($args)
    if ($files.Count -eq 0) {
        $newest = Get-ChildItem (Join-Path $global:PolarShare '*.gcode') -ErrorAction SilentlyContinue |
                  Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $newest) { Write-Host 'No file given and no .gcode found on the share.' -ForegroundColor Yellow; return }
        $files = @($newest.FullName)
    }
    python "$global:PolarToolsDir\gcode_check.py" @files
}

function pi-install-helper {
    ssh $global:PolarPiHost 'mkdir -p ~/polargraph-tools'
    scp "$global:PolarPiDir\pi-helper.py" "$global:PolarPiDir\pi-helper.service" "$($global:PolarPiHost):~/polargraph-tools/"
    if ($LASTEXITCODE -ne 0) { Write-Host 'Could not copy the helper to the Pi.' -ForegroundColor Red; return }
    ssh -t $global:PolarPiHost 'sudo install -m 644 ~/polargraph-tools/pi-helper.service /etc/systemd/system/pi-helper.service && sudo systemctl daemon-reload && sudo systemctl enable pi-helper && sudo systemctl restart pi-helper && sleep 3 && systemctl is-active pi-helper && journalctl -u pi-helper -n 5 --no-pager -o cat'
}
