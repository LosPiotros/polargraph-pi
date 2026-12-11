# polargraph-pi

**Polargraph project:** [TSP art tool](https://github.com/LosPiotros/tsp-art-tool) · [grbl firmware](https://github.com/LosPiotros/polargraph-grbl) · **Raspberry Pi side** (this repo)

The small programs around CNCjs on the Raspberry Pi that drives the plotter, plus a PowerShell toolbox for the Windows PC.
They **watch, check, log and tell you**. They never drive the plotter: CNCjs does that.

<p align="center"><img src="docs/img/overview.svg" alt="The PC or phone sends a G-code file to the Raspberry Pi. On the Pi, CNCjs runs the plot over USB to the Uno; pi-helper and grbl-notify only read from CNCjs. pi-helper shows a status page inside CNCjs; grbl-notify sends pushes to your phone through ntfy.sh." width="100%"></p>

> **The one rule:** nothing here opens the Uno's serial port. Opening it resets the Uno, and the pen loses its place.
> Everything goes through the CNCjs web API (read only), SSH, or the `\\polargraph\gcode` share.

## What you get

<p align="center"><img src="docs/img/a-plot.svg" alt="One plot: send the file and see its check and time estimate; start it in CNCjs; at the M0 pause a push says the plotter is waiting; while drawing, a push only comes if something goes wrong; at the end a push says it is done, and the plot is logged." width="100%"></p>

- 🔎 **Check before you plot**: Every new G-code file is checked against the firmware's rules and drawing area. A bad file says **Don't plot** in red.
- ⏱️ **Know how long it takes**: "about 1 h 18 m", learned from how fast *your* plotter really drew the last plots.
- 📱 **Pushes to your phone**: Finished, waiting for you, and every kind of trouble. Pushes that can't go out wait and are sent later.
- 🗂️ **A memory**: Every `$$` change and every plot is logged; daily backups of the Pi's files and settings.
- 🩺 **A health check**: Power, clock, SD card, services: run it after a reboot and see what needs attention.

---

## The status page · `pi/pi-helper.py`

<img src="docs/img/status-page.png" alt="The status page: settings, services, Pi temperature and backups at the top; the newest G-code files with a small picture of each drawing, a time estimate, and the check result (one file says Don't plot in red); the last plots and this month's totals at the bottom." width="420" align="right">

A small service on the Pi (Python standard library only, runs as `pi-helper`). Add its page to CNCjs as a **Custom Widget** (port 8001) and it shows only what CNCjs itself doesn't:

- **Settings:** the saved `$$` against the values the plotter must have.
- **The Pi:** services, temperature, power, free space, and the age of the newest backups.
- **Newest G-code files:** a picture of each path, its length, a time estimate and the check.
- **Last plots and this month:** plots, hours, finished or stopped, and the most common reason for a stop.

It also keeps, in `~/gcode/backup/`:

- `grbl-settings/`: every new `$$` listing (`grbl-YYYY-MM-DD_HHMMSS.txt`) and a `changes.log`
- `plots.csv`: one row per plot, with start, end, file, lines done, duration, result, pauses and a note

**The G-code check** allows only single-line drawing: `G0`/`G1` with X and Y, `G21`, `G90`, `M0`, `M2`. It refuses arcs, Z, servo, inch or relative moves, and every point must be inside the drawing area. The area comes from the TSP art tool's engine (`machine-limits.json`, written on the PC by `pi-install-helper`), and `$28`/`$29` from the plotter's own saved `$$`. **No machine numbers are kept in this repo.**

Read-only, with no buttons. It never shows the CNCjs secret, and it only refreshes while you can see it.

```bash
python3 pi-helper.py --status             # settings, last plots, month totals
python3 pi-helper.py --check FILE.gcode   # check one file (exit code 1 = don't plot)
```

<br clear="right">

## Phone pushes · `notifier/grbl-notify.js`

<img src="docs/img/pushes.svg" alt="Sample pushes: Polargraph finished, Polargraph waiting, Polargraph stalled (in red), Polargraph Pi started (sent late)." width="300" align="right">

Listens to CNCjs like a pendant (it only joins once CNCjs already has the port open) and sends pushes through [ntfy.sh](https://ntfy.sh). Install the ntfy app on your phone and subscribe to your topic.

**🔴 Alarms** (always ring):

- GRBL `error:` / `ALARM:` lines, with the line number
- the Uno resetting mid-plot, or locked until `$H`/`$X`
- the serial port closing or failing during a plot
- a plot stuck for 5 minutes (stall; a pause doesn't count)
- under-voltage during a plot
- CNCjs not reachable

**🟢 Info** (silent in quiet hours):

- plot finished, with its time
- waiting for you: the `M0` "pen ready?" pause or an `M6` pen change
- the Pi started, with its power and service state

No internet? Pushes wait in `pending-pushes.json` and go out later, marked *sent late*.

<br clear="right">

Settings live in the service file on the Pi, never in this repo:

| Variable | What |
|---|---|
| `NTFY_TOPIC` | your ntfy topic (required) |
| `NTFY_CLICK` | page to open when you tap a push, e.g. CNCjs or the status page |
| `QUIET_HOURS` | e.g. `22-7`: info pushes are silent then |
| `STALL_MIN` | minutes without progress before a stall alarm (default 5) |
| `GRBL_PORT` · `CNCJS_URL` · `CNCRC` · `NTFY_QUEUE` | serial port, CNCjs address, CNCjs settings file, where unsent pushes wait |

```bash
cd ~/grbl-notify && npm install socket.io-client@2 jsonwebtoken
NTFY_TOPIC=your-topic node grbl-notify.js --test   # one test push to your phone
```

## Health check and backups · `pi/`

| Script | When | What |
|---|---|---|
| `pi-check.sh` | after a reboot (`pi-check` on the PC) | **Read-only.** Power now and since boot, CPU and temperature; the Pi tuning from the [optimization plan](docs/pi-optimization-plan.md); Uno and CNCjs; services; whether the clock synced (the Pi 3B+ has no battery clock); SD card errors and a read-only card. Writes `~/pi-check.txt`. |
| `pi-files-backup.sh` | every boot (cron) | `~/grbl-notify`, `~/polargraph-tools` and the three service files into `~/gcode/backup/pi-files-<weekday>.tgz` (7 rolling copies) |
| `cncrc-backup.sh` | daily (cron) | the CNCjs settings (macros, watch folder) into `~/gcode/backup/cncrc-<weekday>.json`, **without** its secret |

The backups stay on the SD card until `pi-backup` copies them to the PC.

## PowerShell toolbox · `tools/plotter-tools.ps1`

Load it once from your PowerShell profile ([setup](docs/setup-and-macros.md)), then type `plotter-help`.

| Command | Does |
|---|---|
| `pi-send file.gcode` | copy a drawing to the Pi, then show its check and time estimate |
| `pi-check` | run the health check, save the report on the PC |
| `pi-power` | under-voltage now and since boot, CPU speed, temperature |
| `pi-settings` | `$$` as CNCjs has it, recent changes, last plots |
| `pi-plots [n]` | the last *n* plots as a table |
| `pi-logs [n]` | the last *n* log lines of CNCjs, grbl-notify and pi-helper |
| `pi-backup` | copy `\\polargraph\gcode\backup` to the PC |
| `pi-reboot` | reboot the Pi (asks first: park the pen at home) |
| `pi-install-helper` | install or update pi-helper, the machine limits and grbl-notify on the Pi |
| `pi [cmd]` | SSH to the Pi, or run one command there |

Your own values (the Pi's address, a data folder) go in `$HOME\.plotter-local.ps1`, outside the repo.

## What's where

```
polargraph-pi/
├── pi/                        copied to the Pi (~/polargraph-tools)
│   ├── pi-helper.py           status page, $$ backup, plot history, G-code check
│   ├── pi-helper.service      its systemd service
│   ├── pi-check.sh            read-only health check
│   ├── pi-files-backup.sh     daily backup of the Pi's files
│   └── cncrc-backup.sh        daily backup of the CNCjs settings (no secret)
├── notifier/
│   └── grbl-notify.js         phone pushes (copied to ~/grbl-notify)
├── tools/                     runs on the Windows PC
│   ├── plotter-tools.ps1      the pi-* commands
│   └── export-machine-limits.py   drawing area from the TSP art tool's engine
├── tests/                     run on the PC and on GitHub
├── docs/                      setup, CNCjs macros, the Pi optimization plan, pictures
└── .github/workflows/         tests on every push
```

## Install or update

On the PC, with no plot running:

```powershell
pi-install-helper
```

This copies `pi/` and the notifier to the Pi, writes the machine limits from the TSP art tool's engine (that needs Python with numpy on the PC, like the TSP art tool), and restarts both services. First-time setup of the toolbox and the CNCjs macros is in [docs/setup-and-macros.md](docs/setup-and-macros.md).

## Tests

```bash
python -m pytest -q tests                  # pi-helper (standard library + pytest)
node --test tests/grbl-notify.test.js      # grbl-notify (no packages needed)
```

GitHub runs both on every push, plus shellcheck on the scripts and a parse check of the toolbox.

## Secrets

None are stored here. The ntfy topic comes from the environment, the CNCjs secret is read from `~/.cncrc` on the Pi when needed, and the backups leave it out.
