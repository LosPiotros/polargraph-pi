# polargraph-pi

Raspberry Pi 3B+ side of a DIY polargraph (CNCjs drives a grbl-polargraph Uno over USB), plus the Windows PowerShell toolbox.

| Folder | What |
|---|---|
| `pi/pi-helper.py` + `pi-helper.service` | read-only status page (port 8001), reads the CNCjs web API only |
| `pi/pi-check.sh` | health check of the Pi, services and CNCjs |
| `pi/pi-files-backup.sh` | backup of the Pi config files |
| `pi/pi-optimization-plan.md` | Pi tuning notes |
| `notifier/grbl-notify.js` | phone push notifications through ntfy.sh (set `NTFY_TOPIC` in the environment) |
| `tools/plotter-tools.ps1` | PowerShell toolbox on the PC (`plotter-help`) |

Secrets are never stored here: the ntfy topic comes from the environment and the CNCjs secret is read from `~/.cncrc` on the Pi at runtime.
Only CNCjs may open the Uno serial port; everything here uses the CNCjs web API.
