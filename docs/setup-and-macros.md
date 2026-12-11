# Polargraph helper tools (2026-12-06)

**[PS]** = Windows PowerShell. **[Pi]** = at the `pi@Polargraph:~ $` prompt.
Files on your PC, in this repository: `tools\` (PC tools), `pi\` and `notifier\` (things that go to the Pi).
None of these open the Uno's serial port.

## 17. PowerShell toolbox: set up once
[PS], in the folder of this repository (where `tools\` is), paste all 4 lines:
```
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force
if (-not (Test-Path $PROFILE)) { New-Item -ItemType File -Force $PROFILE | Out-Null }
if (-not (Select-String -Quiet -Path $PROFILE -Pattern 'plotter-tools.ps1')) { Add-Content $PROFILE ". `"$PWD\tools\plotter-tools.ps1`"" }
. $PROFILE; plotter-help
```
The first line lets PowerShell load your own scripts (your profile); the third writes this folder's full path into it. Every new PowerShell window now has these commands.

**Your own values:** the toolbox expects the Pi as `pi@polargraph` and keeps its outputs in `data\` here (ignored by git). To change either, create `$HOME\.plotter-local.ps1` (outside the repository, so it is never committed), for example:
```
$global:PolarPiHost  = 'pi@192.168.1.50'
$global:PolarDataDir = "$HOME\Documents\polargraph-data"
```

| Command | What it does |
|---|---|
| `plotter-help` | the list below |
| `pi` | SSH to the Pi. `pi uptime` runs one command |
| `pi-check` | the 3-line Pi check in one go, saves `data\pi-check.txt` |
| `pi-power` | under-voltage now / since boot, CPU MHz, temperature |
| `pi-logs` / `pi-logs 100` | last log lines of CNCjs, grbl-notify and pi-helper |
| `pi-reboot` | asks "pen parked at home?", then reboots the Pi |
| `pi-backup` | copies `\\polargraph\gcode\backup` (cncrc without the secret, $$ backups, plot history) to `data\backup` |
| `pi-settings` | the $$ values CNCjs has, recent $$ changes, last plots |
| `pi-plots` / `pi-plots 50` | plot history as a table |
| `pi-send file.gcode` | copies a G-code file to the Pi's watch folder, then shows pi-helper's check (firmware commands, drawing area) and time estimate |
| `pi-install-helper` | installs or updates 19+20 on the Pi, with the machine limits from the TSP art tool's engine and the new grbl-notify.js (needs Python with numpy on the PC, like the TSP art tool) |

## 19 + 20. $$ backup and plot history (service on the Pi)
Install once, [PS] (asks for the Pi password once):
```
pi-install-helper
```
It prints `active` when it runs. What it does, by reading CNCjs's web API only:
- **$$ backup:** when CNCjs has a $$ listing that differs from the last saved one, it saves `~/gcode/backup/grbl-settings/grbl-<date>_<time>.txt` and writes the changes to `changes.log` (for example `$29 174.4 -> 170`). CNCjs reads $$ when it connects to the Uno and whenever you type `$$` in its console. Type `$$` after changing a setting so the backup sees it.
- **Plot history:** one row per plot in `~/gcode/backup/plots.csv`: start, end, file, lines done of total, %, duration, finished/stopped, pauses. Pauses count error stops and your own pauses.
Look at it with `pi-settings` and `pi-plots`, or open `\\polargraph\gcode\backup` in Explorer.
To remove it: [Pi] `sudo systemctl disable --now pi-helper`

## 21. CNCjs macros: step by step
1. Open CNCjs in the browser and connect to the Uno as usual (pen at home).
2. Find the **Macro** widget in the right column. If it isn't there, click **Manage Widgets** at the top of the right column and tick **Macro**.
3. In the Macro widget, click the **+** (New Macro) button.
4. Type the **Macro Name**, paste the **Macro Commands** from below, then click **OK** / **Save**.
5. Repeat for each macro. To run one, click the ▶ (play) icon next to its name while CNCjs shows **Idle**.

**Park at home**: moves the pen to home in machine coordinates, so it works whatever the work offset is:
```
G90
G53 G0 X322.5 Y174.4
```
(Only right if the Uno has not been reset away from home since you last homed. If you change `$28` or `$29`, change these numbers too: X = $28 / 2, Y = $29.)

**Test square**: a 100 x 100 mm square with one diagonal, starting from home:
```
G21
G90
F1200
G0 X-50 Y50
G1 X50 Y50
G1 X50 Y150
G1 X-50 Y150
G1 X-50 Y50
G1 X50 Y150
G0 X0 Y0
```
With no pen lift, the moves from home to the corner and back are drawn too. Measure the top, bottom, left and right sides and both diagonals (one is drawn; measure the other corner to corner), and send me the numbers. `polar_square.py` in docs still has old settings built in (160 / 157.5), so don't use it as is.

**Show settings**: GRBL settings, coordinate offsets (G54 should be about X322.5 Y174.4) and build info:
```
$$
$#
$I
```
The answers appear in the Console widget.

Your existing macros (Set home, Off, On) stay as they are.
