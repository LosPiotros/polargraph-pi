# Polargraph helper tools (2026-12-06)

**[PS]** = Windows PowerShell. **[Pi]** = at the `pi@Polargraph:~ $` prompt.
Files on your PC: `polargraph\tools\` (PC tools) and `polargraph\pi\` (things that go to the Pi).
None of these open the Uno's serial port.

## 17. PowerShell toolbox: set up once
[PS], paste all 4 lines:
```
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force
if (-not (Test-Path $PROFILE)) { New-Item -ItemType File -Force $PROFILE | Out-Null }
if (-not (Select-String -Quiet -Path $PROFILE -Pattern 'plotter-tools.ps1')) { Add-Content $PROFILE '. "%USERPROFILE%\Documents\polargraph\tools\plotter-tools.ps1"' }
. $PROFILE; plotter-help
```
The first line lets PowerShell load your own scripts (your profile). Every new PowerShell window now has these commands:

| Command | What it does |
|---|---|
| `plotter-help` | the list below |
| `pi` | SSH to the Pi. `pi uptime` runs one command |
| `pi-check` | the 3-line Pi check in one go, saves `pi\pi-check.txt` |
| `pi-power` | under-voltage now / since boot, CPU MHz, temperature |
| `pi-logs` / `pi-logs 100` | last log lines of CNCjs, grbl-notify and pi-helper |
| `pi-reboot` | asks "pen parked at home?", then reboots the Pi |
| `pi-backup` | copies `\\polargraph\gcode\backup` (cncrc, $$ backups, plot history) to `pi\backup` |
| `pi-settings` | the $$ values CNCjs has, recent $$ changes, last plots |
| `pi-plots` / `pi-plots 50` | plot history as a table |
| `gcode-check` | checks the newest .gcode on the share; `gcode-check C:\path\file.gcode` for a given file |
| `pi-install-helper` | installs or updates 19+20 on the Pi |

## 18. G-code check and estimate
Drag one or more `.gcode` files onto `tools\gcode-check.bat`, or use `gcode-check` in PowerShell.
It shows size, position (work and machine mm), pen and travel distance, an estimated time, and where it ends.
It also flags these as ERRORs:
- moves outside the drawing area (error:33)
- moves in the belt-tension no-go zone of firmware 20261206 (it only matters once that firmware is flashed)
- G1 before any F, arcs, inches, relative moves, lines over 70 characters
Warnings cover M3/M5 pen commands, M0 pauses, G92/G10 and non-ASCII text.
It reuses the TSP art tool's time estimate and settings and assumes the live $$ (645 / 174.4 / F1200 / accel 100). Other values: `python gcode_check.py --m29 170 file.gcode` (see `--help`).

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
