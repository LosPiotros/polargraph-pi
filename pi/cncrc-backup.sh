#!/bin/bash
# cncrc-backup.sh - daily copy of the CNCjs settings (~/.cncrc: macros, watch folder, ...) into
# ~/gcode/backup, one per weekday, WITHOUT the "secret" field: ~/gcode is shared over SMB, and
# with the secret anyone who can read the share could control the plotter through CNCjs.
# Crontab line:  0 3 * * * bash /home/pi/polargraph-tools/cncrc-backup.sh
out=/home/pi/gcode/backup/cncrc-$(date +%a).json
if python3 - "$HOME/.cncrc" > "$out.part" <<'PY'
import json, sys
with open(sys.argv[1], encoding='utf-8') as f:
    data = json.load(f)
data.pop('secret', None)
print(json.dumps(data, indent=1))
PY
then
  mv "$out.part" "$out" && echo "saved $out (secret left out)"
else
  rm -f "$out.part"
  echo "cncrc-backup: could not read $HOME/.cncrc" >&2
  exit 1
fi
