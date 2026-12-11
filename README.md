# polargraph-pi

**Polargraph project:** [TSP art tool](https://github.com/LosPiotros/tsp-art-tool) · [grbl firmware](https://github.com/LosPiotros/polargraph-grbl) · **Raspberry Pi side**

Everything around CNCjs on the Raspberry Pi 3B+ that drives the plotter, plus the PowerShell toolbox on the Windows PC.
**Nothing here opens the Uno's serial port** (that would reset it): everything goes through the CNCjs web API, SSH or the `\\polargraph\gcode` share.

| Folder | Runs on | What |
|---|---|---|
| [`pi/`](pi) | Pi | helper service, health check, daily backup |
| [`notifier/`](notifier) | Pi | phone alerts |
| [`tools/`](tools) | Windows PC | `plotter-*` PowerShell commands |

## pi-helper.py: settings backup, plot history, status page

Python standard library only. Runs as the `pi-helper` systemd service ([`pi-helper.service`](pi/pi-helper.service)).

- **`$$` backup:** whenever CNCjs sees a `$$` listing that differs from the last one, it is saved as `~/gcode/backup/grbl-settings/grbl-YYYY-MM-DD_HHMMSS.txt`, and the differences go to `changes.log`.
- **Plot history:** one row per plot in `~/gcode/backup/plots.csv` (start, end, file, lines sent of total, duration, result, pauses).
- **Status page on port 8001** (a CNCjs Custom Widget): shows only what needs attention, such as `$$` against the expected values, service states, backup times, Pi temperature, power flags, free space, the newest G-code files, the last plots and this month's totals (plots, hours, finished or stopped, the most common stop reason). Read-only, and it never shows the CNCjs secret. It only refreshes while it can be seen.
- **G-code check:** every newest file gets a small picture of its path, and a check against the firmware: only single-line commands (`G0`/`G1` with X and Y, `G21`, `G90`, `M0`, `M2`) and every point inside the drawing area. A file that fails shows **Don't plot** in red. The area comes from the TSP art tool's engine (`machine-limits.json`, written on the PC by `pi-install-helper`) with the live `$28`/`$29` from the saved `$$`; no machine numbers are kept in this repo.
- **Time estimate:** "about 2 h 10 m" for each file, from how fast your plotter really drew the last finished plots.
- `python3 pi-helper.py --status` prints the settings, plots and month totals in the terminal; `python3 pi-helper.py --check FILE.gcode` checks one file.

## grbl-notify.js: phone alerts

Joins CNCjs like a pendant (only once CNCjs already has the port open) and sends [ntfy.sh](https://ntfy.sh) pushes for:

- GRBL `error:` and `ALARM:` lines, with the G-code line number
- the Uno resetting during a plot, and the plotter locked until `$H`/`$X`
- the serial port closing or failing during a job
- a plot that stops moving for 5 minutes (stall) while not paused
- under-voltage during a plot
- CNCjs not reachable
- **info:** a plot finished (with its time), the plotter waiting for you (`M0` pause or `M6` pen change), and the Pi started (with its power and service state)

Pushes that fail (no internet, ntfy down) wait in `pending-pushes.json` and go out when the connection is back, marked "sent late". In quiet hours, info pushes arrive silently; alarms always ring.

```bash
cd ~/grbl-notify && npm install socket.io-client@2 jsonwebtoken
NTFY_TOPIC=your-topic node grbl-notify.js --test   # one test push
```

Settings come from the environment (put them in the service file on the Pi, never in this repo):

| Variable | What |
|---|---|
| `NTFY_TOPIC` | your ntfy topic (required) |
| `NTFY_CLICK` | page to open when you tap a push, for example the CNCjs page or the status page (optional) |
| `QUIET_HOURS` | for example `22-7`: info pushes are silent then (optional) |
| `STALL_MIN` | minutes without progress before a stall alarm (default 5) |
| `GRBL_PORT`, `CNCJS_URL`, `CNCRC`, `NTFY_QUEUE` | as before; `NTFY_QUEUE` is where unsent pushes wait |

Tests: `node --test notifier/grbl-notify.test.js` (no packages needed).

## pi-check.sh: read-only health check

Run it after a reboot. It changes nothing, and asks for sudo once (press Enter to skip). Output goes to the screen and to `~/pi-check.txt`.

Checks: boot time and uptime · under-voltage now and since boot, CPU speed and temperature · the Pi tuning from [`pi-optimization-plan.md`](pi/pi-optimization-plan.md) · Uno and CNCjs · services and tools · the clock synced over the internet (the Pi 3B+ has no battery clock) · SD card errors and a read-only card.

## pi-files-backup.sh: daily backup

Archives `~/grbl-notify`, `~/polargraph-tools` and the three service files to `~/gcode/backup/pi-files-<weekday>.tgz`, keeping 7 rolling copies.

## tools/plotter-tools.ps1: PowerShell toolbox (Windows)

Load it from your PowerShell profile (see [`README-tools.md`](tools/README-tools.md)), then type `plotter-help`.

| Command | Does |
|---|---|
| `pi [cmd]` | SSH to the Pi, or run one command there |
| `pi-check` | run `pi-check.sh`, save the report on the PC |
| `pi-power` | under-voltage now and since boot, CPU speed, temperature |
| `pi-logs [n]` | last *n* log lines of CNCjs, grbl-notify and pi-helper |
| `pi-reboot` | reboot the Pi (asks first: park the pen at home) |
| `pi-backup` | copy `\\polargraph\gcode\backup` to the PC |
| `pi-settings` | GRBL `$$` as CNCjs has it, recent changes, last plots |
| `pi-plots [n]` | last *n* plots from the plot history |
| `pi-send file` | copy a G-code file to the Pi, show its check and time estimate |
| `pi-install-helper` | install or update pi-helper (with the machine limits) and grbl-notify on the Pi |

## Secrets

None are stored here. The ntfy topic comes from the environment, and the CNCjs secret is read from `~/.cncrc` on the Pi at runtime.
