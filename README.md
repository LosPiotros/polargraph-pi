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

- **`$$` backup:** whenever CNCjs sees a `$$` listing that differs from the last one, it is saved as `~/gcode/backup/grbl-settings/grbl-YYYY-MM-DD_HHMM.txt`, and the differences go to `changes.log`.
- **Plot history:** one row per plot in `~/gcode/backup/plots.csv` (start, end, file, lines sent of total, duration, result, pauses).
- **Status page on port 8001** (a CNCjs Custom Widget): shows only what needs attention, such as `$$` against the expected values, service states, backup times, Pi temperature, power flags, free space, the newest G-code files and the last plots. Read-only, and it never shows the CNCjs secret.
- `python3 pi-helper.py --status` prints the same in the terminal.

## grbl-notify.js: phone alerts

Joins CNCjs like a pendant (only once CNCjs already has the port open) and sends [ntfy.sh](https://ntfy.sh) pushes for:

- GRBL `error:` and `ALARM:` lines, with the G-code line number
- the Uno resetting during a plot, and the plotter locked until `$H`/`$X`
- the serial port closing or failing during a job
- CNCjs not reachable

```bash
cd ~/grbl-notify && npm install socket.io-client@2 jsonwebtoken
NTFY_TOPIC=your-topic node grbl-notify.js --test   # one test push
```

Settings come from the environment: `NTFY_TOPIC`, `GRBL_PORT`, `CNCJS_URL`, `CNCRC`.

## pi-check.sh: read-only health check

Run it after a reboot. It changes nothing, and asks for sudo once (press Enter to skip). Output goes to the screen and to `~/pi-check.txt`.

Checks: boot time and uptime · under-voltage now and since boot, CPU speed and temperature · the Pi tuning from [`pi-optimization-plan.md`](pi/pi-optimization-plan.md) · Uno and CNCjs · services and tools.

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
| `gcode-check [files]` | check G-code before plotting (default: newest file on the share) |
| `pi-install-helper` | install or update pi-helper on the Pi |

## Secrets

None are stored here. The ntfy topic comes from the environment, and the CNCjs secret is read from `~/.cncrc` on the Pi at runtime.
